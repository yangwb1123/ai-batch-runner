"""Registration-time transport selection respects existing client policy hooks."""

from types import MethodType, SimpleNamespace
from functools import cached_property

import pytest

from pbatch.hub_client import HubClient
from pbatch.hub_gateway_batch import negotiated_version

REGISTERED = {'event_batch_version': 1, 'generation': 1}


class SingleHook(HubClient):
    def send_event(self, event, **scope):
        raise AssertionError('negotiation must not invoke the single-event hook')


class ExplicitBatch(SingleHook):
    def send_events(self, events, **scope):
        return super().send_events(events, **scope)


class SameLayerHooks(HubClient):
    def send_event(self, event, **scope):
        return super().send_event(event, **scope)

    def send_events(self, events, **scope):
        return super().send_events(events, **scope)


class BatchParent(HubClient):
    def send_events(self, events, **scope):
        return super().send_events(events, **scope)


class NewerSingle(BatchParent):
    def send_event(self, event, **scope):
        return super().send_event(event, **scope)


class InheritedSingle(SingleHook):
    pass


class ExplicitAlias(SingleHook):
    send_events = HubClient.send_events


class BatchProperty(HubClient):
    @property
    def send_events(self):
        return HubClient.send_events.__get__(self, type(self))


class NewerSingleThanProperty(BatchProperty):
    def send_event(self, event, **scope):
        return super().send_event(event, **scope)


class SingleProperty(HubClient):
    @property
    def send_event(self):
        return HubClient.send_event.__get__(self, type(self))


class BatchOverSingleProperty(SingleProperty):
    def send_events(self, events, **scope):
        return super().send_events(events, **scope)


def client(kind=HubClient):
    return kind('http://127.0.0.1:8788', 'synthetic-no-transport-token')


@pytest.mark.parametrize('kind,version', [(HubClient, 1), (SingleHook, 0),
    (InheritedSingle, 0), (ExplicitBatch, 1), (SameLayerHooks, 1),
    (BatchParent, 1), (NewerSingle, 0), (ExplicitAlias, 1),
    (BatchProperty, 1), (NewerSingleThanProperty, 0), (BatchOverSingleProperty, 1)])
def test_effective_mro_hook_owner_selects_transport_before_any_post(kind, version):
    value = client(kind)
    value._request = lambda *_args, **_kwargs: pytest.fail('negotiation must not perform HTTP')
    assert negotiated_version(REGISTERED, value) == version


def _single(_self, event, **scope):
    raise AssertionError('policy hook is never run during transport selection')


@pytest.mark.parametrize('kind', [HubClient, ExplicitBatch])
def test_new_instance_single_hook_prevents_bypassing_its_inherited_batch(kind):
    value = client(kind)
    value.send_event = MethodType(_single, value)
    assert negotiated_version(REGISTERED, value) == 0


def test_explicit_instance_batch_is_same_layer_opt_in():
    value = client(SingleHook)
    value.send_event = MethodType(_single, value)
    value.send_events = HubClient.send_events.__get__(value, type(value))
    assert negotiated_version(REGISTERED, value) == 1


def test_hidden_instance_batch_cannot_override_a_data_descriptor_opt_in():
    value = client(NewerSingleThanProperty)
    value.__dict__['send_events'] = HubClient.send_events.__get__(value, type(value))
    assert value.send_events.__func__ is HubClient.send_events
    assert negotiated_version(REGISTERED, value) == 0


def test_data_descriptor_single_ignores_an_ineffective_instance_shadow():
    value = client(BatchOverSingleProperty)
    value.__dict__['send_event'] = MethodType(_single, value)
    assert value.send_event.__func__ is HubClient.send_event
    assert negotiated_version(REGISTERED, value) == 1


@pytest.mark.parametrize('version', [True, False, None, '1', 2, 1.0])
def test_invalid_present_advertisement_cannot_escape_through_legacy_hook(version):
    with pytest.raises(RuntimeError, match='version'):
        negotiated_version(dict(REGISTERED, event_batch_version=version), client(SingleHook))


@pytest.mark.parametrize('generation', [True, '1', 0, 1.0, 10000000000])
def test_invalid_generation_is_rejected_before_hook_compatibility(generation):
    with pytest.raises(RuntimeError, match='generation'):
        negotiated_version(dict(REGISTERED, generation=generation), client(SingleHook))


def test_missing_advertisement_remains_legacy_and_does_not_run_a_hook():
    assert negotiated_version({'generation': 1}, client(ExplicitBatch)) == 0


def test_non_hubclient_duck_transport_retains_explicit_callable_contract():
    duck = SimpleNamespace(send_event=lambda *_args, **_kwargs: None,
                           send_events=lambda *_args, **_kwargs: None)
    assert negotiated_version(REGISTERED, duck) == 1
    duck.send_events = None
    with pytest.raises(RuntimeError, match='send_events'):
        negotiated_version(REGISTERED, duck)


class CachedBatchParent(HubClient):
    @cached_property
    def send_events(self):
        return HubClient.send_events.__get__(self, type(self))


class NewerSingleThanCachedBatch(CachedBatchParent):
    def send_event(self, event, **scope):
        return super().send_event(event, **scope)


class ExplicitBatchOverCached(NewerSingleThanCachedBatch):
    def send_events(self, events, **scope):
        return super().send_events(events, **scope)


@pytest.mark.parametrize('warm', [False, True])
def test_cached_batch_property_is_not_explicit_instance_authorization(warm):
    value = client(NewerSingleThanCachedBatch)
    if warm:
        assert callable(value.send_events)
        assert 'send_events' in value.__dict__
    assert negotiated_version(REGISTERED, value) == 0


def test_explicit_child_batch_over_cached_parent_remains_v1():
    assert negotiated_version(REGISTERED, client(ExplicitBatchOverCached)) == 1


class CacheOnLookup:
    def __get__(self, instance, owner=None):
        value = HubClient.send_events.__get__(instance, owner)
        if instance is not None:
            instance.__dict__['send_events'] = value
        return value


class OpaqueStaticmethod(CacheOnLookup, staticmethod):
    pass


class OpaqueClassmethod(CacheOnLookup, classmethod):
    pass


@pytest.mark.parametrize('wrapper', [OpaqueStaticmethod, OpaqueClassmethod])
@pytest.mark.parametrize('warm', [False, True])
def test_self_caching_method_wrapper_subclasses_do_not_authorize_batch(wrapper, warm):
    class Parent(HubClient):
        send_events = wrapper(lambda *_args, **_scope: None)

    class Child(Parent):
        send_event = SingleHook.send_event

    value = client(Child)
    if warm:
        assert callable(value.send_events) and 'send_events' in value.__dict__
    assert negotiated_version(REGISTERED, value) == 0


class CachedSingleParent(HubClient):
    @cached_property
    def send_event(self):
        return HubClient.send_event.__get__(self, type(self))


class ExplicitBatchOverCachedSingle(CachedSingleParent):
    def send_events(self, events, **scope):
        return super().send_events(events, **scope)


def test_cold_cached_single_allows_explicit_child_batch_definition():
    assert negotiated_version(REGISTERED, client(ExplicitBatchOverCachedSingle)) == 1


def test_warmed_single_cache_conservatively_keeps_its_effective_instance_hook():
    value = client(ExplicitBatchOverCachedSingle)
    assert callable(value.send_event) and 'send_event' in value.__dict__
    assert negotiated_version(REGISTERED, value) == 0


@pytest.mark.parametrize('warm', [False, True])
def test_real_instance_single_override_over_cached_parent_remains_protected(warm):
    value = client(ExplicitBatchOverCachedSingle)
    if warm:
        assert callable(value.send_event)
    value.send_event = MethodType(_single, value)
    assert value.send_event.__func__ is _single
    assert negotiated_version(REGISTERED, value) == 0
