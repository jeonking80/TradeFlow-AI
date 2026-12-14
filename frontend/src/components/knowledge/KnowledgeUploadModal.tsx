"use client";

import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
} from "react";
import {
  AlertCircle,
  AlertTriangle,
  FileText,
  Loader2,
  Upload,
  UploadCloud,
  X,
} from "lucide-react";

import { ApiError, apiFetch } from "@/lib/api";
import type { KnowledgeCategory, KnowledgeDocumentItem } from "@/lib/types";
import {
  KNOWLEDGE_CATEGORIES,
  formatFileSize,
  formatKnowledgeError,
} from "./constants";

interface KnowledgeUploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  onUploaded: (document: KnowledgeDocumentItem) => void;
}

const MAX_PDF_SIZE_BYTES = 20 * 1024 * 1024; // 20MB

function validatePdfFile(file: File): string | null {
  const lowerName = file.name.toLowerCase();
  if (!lowerName.endsWith(".pdf")) {
    return "PDF 파일(.pdf)만 업로드할 수 있습니다.";
  }
  if (file.size <= 0) {
    return "빈 파일은 업로드할 수 없습니다.";
  }
  if (file.size > MAX_PDF_SIZE_BYTES) {
    return `파일 크기가 최대 허용 용량(20MB)을 초과했습니다. (현재 ${formatFileSize(file.size)})`;
  }
  return null;
}

export function KnowledgeUploadModal({
  isOpen,
  onClose,
  onUploaded,
}: KnowledgeUploadModalProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState<KnowledgeCategory | "">("");
  const [categoryTouched, setCategoryTouched] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorTone, setErrorTone] = useState<"error" | "warning">("error");

  useEffect(() => {
    if (!isOpen) return;
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !uploading) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, uploading, onClose]);

  useEffect(() => {
    if (!isOpen) {
      setSelectedFile(null);
      setTitle("");
      setCategory("");
      setCategoryTouched(false);
      setIsDragging(false);
      setErrorMessage(null);
      setErrorTone("error");
    }
  }, [isOpen]);

  if (!isOpen) {
    return null;
  }

  function handleSelectFile(file: File | null) {
    setErrorMessage(null);
    setErrorTone("error");
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const validationErr = validatePdfFile(file);
    if (validationErr) {
      setErrorMessage(validationErr);
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
  }

  function handleFileInputChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0] ?? null;
    handleSelectFile(file);
    e.target.value = "";
  }

  function handleDragOver(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    if (!uploading && !isDragging) {
      setIsDragging(true);
    }
  }

  function handleDragLeave(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    if (uploading) return;
    const file = e.dataTransfer.files?.[0] ?? null;
    handleSelectFile(file);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErrorMessage(null);
    setErrorTone("error");

    if (!selectedFile) {
      setErrorMessage("업로드할 PDF 파일을 먼저 선택하거나 드롭해 주세요.");
      return;
    }

    const validationErr = validatePdfFile(selectedFile);
    if (validationErr) {
      setErrorMessage(validationErr);
      return;
    }

    if (!category) {
      setCategoryTouched(true);
      setErrorMessage("문서 분류를 선택해 주세요.");
      return;
    }

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("category", category);
    if (title.trim() !== "") {
      formData.append("title", title.trim());
    }

    setUploading(true);
    try {
      const created = await apiFetch<KnowledgeDocumentItem>(
        "/api/v1/knowledge/documents",
        {
          method: "POST",
          body: formData,
        },
      );
      onUploaded(created);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setErrorTone("warning");
      } else {
        setErrorTone("error");
      }
      setErrorMessage(formatKnowledgeError(err, "upload"));
    } finally {
      setUploading(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="knowledge-upload-modal-title"
      onClick={() => {
        if (!uploading) onClose();
      }}
    >
      <div
        className="w-full max-w-lg overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-50 text-sky-600">
              <Upload className="h-4 w-4" />
            </div>
            <div>
              <h3
                id="knowledge-upload-modal-title"
                className="text-sm font-bold text-slate-900"
              >
                사내 지식 문서 PDF 업로드
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                업로드된 PDF는 페이지 단위로 분할되어 벡터 검색 인덱스에 등록됩니다.
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={uploading}
            onClick={onClose}
            aria-label="닫기"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-4 px-6 py-5">
          {errorMessage && (
            <div
              className={`flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-xs leading-relaxed ${
                errorTone === "warning"
                  ? "border-amber-200 bg-amber-50 text-amber-900"
                  : "border-rose-200 bg-rose-50 text-rose-800"
              }`}
              role="alert"
            >
              {errorTone === "warning" ? (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              ) : (
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
              )}
              <span>{errorMessage}</span>
            </div>
          )}

          {/* File Dropzone */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold text-slate-700">
              PDF 파일 선택 <span className="text-rose-500">*</span>
            </label>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,application/pdf"
              disabled={uploading}
              onChange={handleFileInputChange}
              className="hidden"
            />
            {!selectedFile ? (
              <div
                role="button"
                tabIndex={uploading ? -1 : 0}
                onClick={() => {
                  if (!uploading) fileInputRef.current?.click();
                }}
                onKeyDown={(e) => {
                  if (!uploading && (e.key === "Enter" || e.key === " ")) {
                    e.preventDefault();
                    fileInputRef.current?.click();
                  }
                }}
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-7 text-center transition ${
                  isDragging
                    ? "border-sky-500 bg-sky-50/70"
                    : "border-slate-300 bg-slate-50/60 hover:border-sky-400 hover:bg-sky-50/30"
                } ${uploading ? "pointer-events-none opacity-60" : ""}`}
              >
                <UploadCloud
                  className={`h-8 w-8 ${
                    isDragging ? "text-sky-600" : "text-slate-400"
                  }`}
                />
                <p className="mt-2 text-xs font-semibold text-slate-700">
                  PDF 파일을 여기에 끌어다 놓거나 클릭하여 선택하세요
                </p>
                <p className="mt-1 text-[11px] text-slate-500">
                  지원 형식: PDF (.pdf) · 최대 20MB
                </p>
              </div>
            ) : (
              <div className="flex items-center justify-between gap-3 rounded-xl border border-sky-200 bg-sky-50/60 px-3.5 py-3">
                <div className="flex min-w-0 items-center gap-2.5">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white text-sky-600 shadow-sm">
                    <FileText className="h-4 w-4" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-xs font-semibold text-slate-900">
                      {selectedFile.name}
                    </p>
                    <p className="text-[11px] text-slate-500">
                      {formatFileSize(selectedFile.size)}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => handleSelectFile(null)}
                  className="rounded-lg p-1.5 text-slate-400 transition hover:bg-white hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
                  title="선택 파일 제거"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            )}
          </div>

          {/* Document Title (Optional) */}
          <div>
            <label
              htmlFor="knowledge-doc-title"
              className="mb-1.5 block text-xs font-semibold text-slate-700"
            >
              문서 제목 <span className="font-normal text-slate-400">(선택)</span>
            </label>
            <input
              id="knowledge-doc-title"
              type="text"
              value={title}
              disabled={uploading}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="미입력 시 파일명을 기준으로 자동 지정됩니다"
              maxLength={200}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-100 disabled:text-slate-500"
            />
          </div>

          {/* Category Dropdown */}
          <div>
            <label
              htmlFor="knowledge-doc-category"
              className="mb-1.5 block text-xs font-semibold text-slate-700"
            >
              문서 분류 <span className="text-rose-500">*</span>
            </label>
            <select
              id="knowledge-doc-category"
              value={category}
              required
              disabled={uploading}
              onBlur={() => setCategoryTouched(true)}
              onChange={(e) => {
                setCategory(e.target.value as KnowledgeCategory);
                setCategoryTouched(true);
                if (errorMessage === "문서 분류를 선택해 주세요.") {
                  setErrorMessage(null);
                }
              }}
              className={`w-full rounded-lg border bg-white px-3 py-2 text-sm focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20 disabled:bg-slate-100 disabled:text-slate-500 ${
                category === "" ? "text-slate-400" : "text-slate-900"
              } ${
                categoryTouched && !category
                  ? "border-amber-400"
                  : "border-slate-300"
              }`}
            >
              <option value="" disabled>
                문서 분류를 선택하세요 (필수)
              </option>
              {KNOWLEDGE_CATEGORIES.map((cat) => (
                <option key={cat.value} value={cat.value} className="text-slate-900">
                  {cat.label}
                </option>
              ))}
            </select>
            {!category && (selectedFile !== null || categoryTouched) && (
              <p className="mt-1.5 text-[11px] font-medium text-amber-700">
                업로드하려면 문서 분류를 반드시 선택해 주세요.
              </p>
            )}
          </div>

          {/* Indexing Progress Indicator */}
          {uploading && (
            <div className="flex items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3">
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-sky-600" />
              <div>
                <p className="text-xs font-semibold text-sky-900">
                  PDF 텍스트 추출 및 벡터 임베딩 인덱싱 중입니다...
                </p>
                <p className="mt-0.5 text-[11px] text-sky-700">
                  문서 페이지 수에 따라 몇 초에서 수십 초가 소요될 수 있습니다.
                </p>
              </div>
            </div>
          )}

          {/* Footer Actions */}
          <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-4">
            <button
              type="button"
              disabled={uploading}
              onClick={onClose}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              취소
            </button>
            <button
              type="submit"
              disabled={uploading || !selectedFile || !category}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {uploading ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  인덱싱 중...
                </>
              ) : (
                <>
                  <Upload className="h-3.5 w-3.5" />
                  업로드 및 인덱싱
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
