import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "NovaCart — AlloyDB Express AI-Native Commerce & Architect X-Ray",
  description:
    "Scale-to-zero AlloyDB Express (PostgreSQL 18) hybrid multimodal AI search, Smart-Batched in-SQL AI Functions, Direct Apache Iceberg Lakehouse analytics, and live Architect X-Ray console.",
  icons: {
    icon: "/favicon.svg",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-[#F7FAFB] text-slate-900 antialiased selection:bg-nova-100 selection:text-nova-900">
        {children}
      </body>
    </html>
  );
}
