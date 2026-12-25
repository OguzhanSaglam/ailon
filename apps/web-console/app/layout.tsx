import "@fontsource-variable/mona-sans/wdth.css";
import "@fontsource-variable/jetbrains-mono";
import "@xyflow/react/dist/style.css";
import "./globals.css";
import type { Metadata, Viewport } from "next";

export const metadata: Metadata = { title: { default: "AILON", template: "%s | AILON" }, description: "Kurumsal agent yönetim platformu" };
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#0f1a17" };

const early = `try{var d=document.documentElement;d.dataset.theme=localStorage.getItem("ailon.theme")||"dark";d.lang=localStorage.getItem("ailon.lang")||(navigator.language.startsWith("tr")?"tr":"en")}catch(e){}`;
export default function Root({ children }: { children: React.ReactNode }) {
  return <html lang="tr" suppressHydrationWarning><head><script dangerouslySetInnerHTML={{ __html: early }} /></head><body>{children}</body></html>;
}
