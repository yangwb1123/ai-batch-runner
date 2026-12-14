import { createThemeStore } from '@iris-ui-kit/theme'
import { lightTheme, darkTheme } from '@iris-ui-kit/tokens'

export const theme = createThemeStore({
  themes: {
    light: { ...lightTheme, colors: { ...lightTheme.colors, 'iris.primary': '#14695e', 'iris.primary.foreground': '#ffffff',
      'iris.background': '#ffffff', 'iris.surface': '#f5f6fa', 'iris.border': '#dfe4eb', 'iris.foreground': '#17212e', 'iris.muted': '#526175' } },
    dark: { ...darkTheme, colors: { ...darkTheme.colors, 'iris.primary': '#79dec9', 'iris.primary.foreground': '#102722',
      'iris.background': '#1b202d', 'iris.surface': '#141722', 'iris.border': '#364252', 'iris.foreground': '#edf2f7', 'iris.muted': '#a9b7c9' } },
  },
  default: 'light',
})
