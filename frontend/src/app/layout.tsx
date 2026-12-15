import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AuthProvider } from "@/lib/auth";
import "./globals.css";

export const metadata: Metadata = {
  title: "TradeFlow AI — 선박 부품 해외영업 업무 플랫폼",
  description:
    "선박 부품 수출 견적, 공급업체 조달 비교, 발주 및 모의 ERP 연동을 지원하는 AI 업무 플랫폼",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <body className="min-h-screen bg-slate-50 text-slate-900">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
