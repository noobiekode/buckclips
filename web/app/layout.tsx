import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Shell } from "@/components/Shell";
import { SessionProvider } from "@/lib/session";

export const metadata: Metadata = {
  title: "buckclips · AI clips from your streams",
  description: "Find the best moments in your streams and VODs and turn them into ready-to-post clips.",
};

export const viewport: Viewport = { themeColor: "#0b0d12" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <SessionProvider>
          <Shell>{children}</Shell>
        </SessionProvider>
      </body>
    </html>
  );
}
