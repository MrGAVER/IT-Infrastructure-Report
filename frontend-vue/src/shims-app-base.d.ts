import type { iconHref } from './appBase'

declare module 'vue' {
  interface ComponentCustomProperties {
    $icon: typeof iconHref
  }
}

export {}
