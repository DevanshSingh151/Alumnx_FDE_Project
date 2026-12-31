import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Alumnx Connect AI — Career & Learning Assistant",
  description:
    "Grounded RAG knowledge assistant, local resume intelligence, 50/30/20 job matching, and feedback vs. sentiment analytics.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="antialiased">{children}</body>
    </html>
  );
}
