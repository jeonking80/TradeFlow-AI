"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  Anchor,
  Info,
  Loader2,
  Lock,
  Mail,
  ShieldCheck,
  UserCheck,
} from "lucide-react";

import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";

const DEMO_QUICK_LOGIN_ENABLED =
  process.env.NEXT_PUBLIC_DEMO_QUICK_LOGIN === "true";

interface DemoAccountOption {
  id: "staff" | "manager";
  label: string;
  title: string;
  email: string;
  password: string;
}

const DEMO_ACCOUNTS: readonly DemoAccountOption[] = DEMO_QUICK_LOGIN_ENABLED
  ? [
      {
        id: "staff",
        label: "담당자 · 김민수",
        title: "해외영업 담당 (일반 업무 · 정상 마진 승인)",
        email: "staff@tradeflow.local",
        password: "Staff1234!",
      },
      {
        id: "manager",
        label: "부서장 · 박지훈",
        title: "해외영업 팀장 (저마진 예외 승인 · 신규 거래처 · 설정)",
        email: "manager@tradeflow.local",
        password: "Manager1234!",
      },
    ]
  : [];

export default function LoginPage() {
  const router = useRouter();
  const { user, loading, login } = useAuth();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!loading && user) {
      router.replace("/dashboard");
    }
  }, [loading, user, router]);

  async function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setErrorMsg(null);
    setSubmitting(true);
    try {
      await login(email.trim(), password);
      router.replace("/dashboard");
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message || "이메일 또는 비밀번호를 확인해 주세요.");
      } else {
        setErrorMsg("서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  function handleFillDemo(account: DemoAccountOption) {
    setEmail(account.email);
    setPassword(account.password);
    setErrorMsg(null);
  }

  return (
    <div className="flex min-h-screen bg-[#0f172a]">
      {/* Left Maritime Brand Panel */}
      <div className="hidden flex-col justify-between p-12 text-slate-200 lg:flex lg:w-1/2">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-sky-500/20 text-sky-400 ring-1 ring-sky-400/30">
            <Anchor className="h-6 w-6" />
          </div>
          <div>
            <div className="text-xl font-bold tracking-tight text-white">
              TradeFlow AI
            </div>
            <div className="text-xs text-slate-400">
              선박 부품 해외영업 업무 지원 플랫폼
            </div>
          </div>
        </div>

        <div className="max-w-lg space-y-6">
          <div className="inline-flex items-center gap-2 rounded-full border border-sky-400/30 bg-sky-500/10 px-3 py-1 text-xs font-medium text-sky-300">
            승인 기반 업무 통제 · 자동 가격 산출 · 모의 ERP 연동
          </div>
          <h2 className="text-3xl font-bold leading-tight text-white">
            선박부품 해외영업 RFQ부터
            <br />
            견적·발주·상업송장까지 한 번에.
          </h2>
          <p className="text-sm leading-relaxed text-slate-400">
            AI는 허용된 조회·초안 작성 기능만 수행하며, 마크업과 마진 계산은
            서버 계산 모듈이 일관되게 처리합니다. 최종 견적 승인, 수주 확정,
            발주 등록은 권한이 확인된 담당자 화면에서만 실행됩니다.
          </p>

          <div className="grid grid-cols-2 gap-3 pt-2 text-xs">
            <div className="rounded-lg border border-slate-800 bg-slate-900/80 p-3.5">
              <div className="font-semibold text-white">업무 데이터 분리 관리</div>
              <p className="mt-1 text-slate-400">
                재고·단가·발주 정보는 모의 ERP에서, 고객사·품목·거래 이력은
                내부 업무 시스템에서 분리 관리합니다.
              </p>
            </div>
            <div className="rounded-lg border border-slate-800 bg-slate-900/80 p-3.5">
              <div className="font-semibold text-white">역할별 승인 통제</div>
              <p className="mt-1 text-slate-400">
                담당자는 일반 견적·발주 업무를 처리하고, 부서장은 저마진
                예외·신규 거래처·운영 정책을 승인합니다.
              </p>
            </div>
          </div>
        </div>

        <div className="text-xs text-slate-500">
          TradeFlow AI 시연 환경 · USD 단일 통화 기준
        </div>
      </div>

      {/* Right Login Card */}
      <div className="flex flex-1 items-center justify-center bg-slate-50 p-6 sm:p-10">
        <div className="w-full max-w-md space-y-6">
          <div className="flex items-center gap-2.5 lg:hidden">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#0f172a] text-sky-400">
              <Anchor className="h-5 w-5" />
            </div>
            <span className="text-lg font-bold text-slate-900">TradeFlow AI</span>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
            <div>
              <h1 className="text-xl font-bold text-slate-900">로그인</h1>
              <p className="mt-1 text-sm text-slate-500">
                담당자 또는 부서장 계정으로 로그인해 주세요.
              </p>
            </div>

            {errorMsg && (
              <div className="mt-4 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{errorMsg}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="mt-6 space-y-4">
              <div>
                <label
                  htmlFor="email"
                  className="block text-xs font-semibold text-slate-700"
                >
                  이메일
                </label>
                <div className="relative mt-1.5">
                  <Mail className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    id="email"
                    type="email"
                    required
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder={
                      DEMO_QUICK_LOGIN_ENABLED
                        ? "staff@tradeflow.local"
                        : "name@tradeflow.local"
                    }
                    className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="password"
                  className="block text-xs font-semibold text-slate-700"
                >
                  비밀번호
                </label>
                <div className="relative mt-1.5">
                  <Lock className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    id="password"
                    type="password"
                    required
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••••••"
                    className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#0f172a] px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                {submitting ? "로그인 중..." : "로그인"}
              </button>
            </form>

            {DEMO_QUICK_LOGIN_ENABLED && (
              <div className="mt-6 border-t border-slate-100 pt-5">
                <div className="mb-2.5 text-xs font-semibold text-slate-600">
                  시연용 계정 빠른 입력
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  {DEMO_ACCOUNTS.map((acct) => (
                    <button
                      key={acct.id}
                      type="button"
                      onClick={() => handleFillDemo(acct)}
                      className={`flex flex-col items-start rounded-lg border p-3 text-left transition ${
                        acct.id === "manager"
                          ? "border-indigo-200 bg-indigo-50/60 hover:bg-indigo-50"
                          : "border-slate-200 bg-slate-50 hover:bg-slate-100"
                      }`}
                    >
                      <div className="flex items-center gap-1.5 text-xs font-bold text-slate-900">
                        {acct.id === "manager" ? (
                          <ShieldCheck className="h-3.5 w-3.5 text-indigo-600" />
                        ) : (
                          <UserCheck className="h-3.5 w-3.5 text-slate-600" />
                        )}
                        <span>{acct.label}</span>
                      </div>
                      <span className="mt-1 text-[11px] leading-snug text-slate-500">
                        {acct.title}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="flex items-start gap-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
            <p className="leading-relaxed">
              본 시스템의 모든 고객사·품목·공급업체·거래 내역은 시연용{" "}
              <span className="font-semibold text-slate-700">가상 데이터</span>
              이며, 실제 기업·상용 ERP와 연동되지 않습니다.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
