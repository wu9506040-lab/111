/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_BRAND_NAME?: string;
  readonly VITE_BRAND_SHORT_NAME?: string;
  readonly VITE_BRAND_TAGLINE?: string;
  readonly VITE_BRAND_LOGO_CHAR?: string;
  readonly VITE_BRAND_WORKSPACE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
