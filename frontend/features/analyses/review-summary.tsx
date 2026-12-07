"use client";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef } from "react";
import { useResource } from "@/lib/api/use-resource";
import { sourcesApi } from "@/features/sources/api";
import {
  extractedSummary,
  isValidCompanyName,
} from "@/features/sources/extracted-summary";
import type { Analysis } from "@/types/analysis";

function publicPageUrl(value: string | null | undefined) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) &&
      !url.username &&
      !url.password
      ? url.href
      : null;
  } catch {
    return null;
  }
}

// Use the analysis snapshot for extracted facts, not a subsequently edited source.
// Loading current source metadata must never block review or approval.
export function ReviewSummary({ analysis }: { analysis: Analysis }) {
  const loader = useCallback(
    (signal: AbortSignal) => sourcesApi.get(analysis.source_id, signal),
    [analysis.source_id],
  );
  const source = useResource(loader);
  const { reload: reloadSource } = source;
  const wasProcessing = useRef(analysis.status === "processing");
  useEffect(() => {
    const processing = analysis.status === "processing";
    if (wasProcessing.current && !processing) {
      reloadSource();
    }
    wasProcessing.current = processing;
  }, [analysis.status, reloadSource]);
  const pdf = analysis.model.startsWith("pdf:");
  const candidateTitle =
    pdf && analysis.candidates.length === 1
      ? analysis.candidates[0].title
      : null;
  const companyTitle =
    analysis.revision === 1 && source.data && !source.data.title
      ? candidateTitle
      : null;
  const {
    title: documentTitle,
    company: parsedCompany,
    companyFromCandidate,
  } = useMemo(
    () => extractedSummary(analysis.input_text, pdf, companyTitle ?? undefined),
    [analysis.input_text, pdf, companyTitle],
  );
  const isFileAnalysis = pdf || analysis.model.startsWith("image:");
  const rawMetadataCompany = source.data?.file_metadata?.company_name;
  const metadataCompany =
    isFileAnalysis &&
    parsedCompany === "자료 내용에서 회사명을 확인하지 못했어요." &&
    rawMetadataCompany &&
    isValidCompanyName(rawMetadataCompany) &&
    (analysis.status !== "failed" ||
      source.data?.extracted_text === analysis.input_text)
      ? rawMetadataCompany
      : null;
  const company = metadataCompany ?? parsedCompany;
  const url = publicPageUrl(source.data?.original_url);
  return (
    <section className="card analysis-summary" aria-label="자료 정보 요약">
      <h2>자료 정보</h2>
      <dl className="extracted-summary">
        <div>
          <dt>자료 제목</dt>
          <dd>
            {source.data?.title ||
              (analysis.model === "pdf:local-v1" ? documentTitle : null) ||
              candidateTitle ||
              documentTitle ||
              (source.loading ? "불러오는 중…" : "제목 정보 없음")}
          </dd>
        </div>
        <div>
          <dt>회사명</dt>
          <dd>
            {company}
            {companyFromCandidate && (
              <span className="small muted"> (찾은 일정 제목에서 확인)</span>
            )}
          </dd>
        </div>
      </dl>
      {url && (
        <a
          className="source-detail-link"
          href={url}
          target="_blank"
          rel="noopener noreferrer"
        >
          자료 페이지 열기 ↗
        </a>
      )}
      {source.error && (
        <p className="small muted">
          자료 정보를 불러오지 못했어요. 일정 검토는 계속할 수 있어요.
        </p>
      )}
      {pdf &&
        analysis.status === "ready" &&
        (analysis.model !== "pdf:local-v1" ||
          analysis.candidates.some(
            (candidate) => !candidate.evidence_page,
          )) && (
          <Link
            className="source-detail-link"
            href={`/sources/${encodeURIComponent(analysis.source_id)}/review?reanalyze=1`}
          >
            PDF 다시 분석하기 →
          </Link>
        )}
      <p className="small muted">
        마감일 근거는 분석 시점의 자료 내용 기준이에요. 자료 제목은 저장한
        제목이나 분석에서 읽은 제목을 표시해요.
      </p>
    </section>
  );
}
