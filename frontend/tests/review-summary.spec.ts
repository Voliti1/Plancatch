import { test, expect } from "@playwright/test";
import { login } from "./fixtures";
import { aiSource, mockAnalyses, readyAnalysis } from "./analysis-fixtures";

const snapshot =
  "광고 메뉴 추천 공고 숨길 내용\n회사명: 예시테크(주)\n마감일 2026.11.03 23:59\n불필요한 전체 자료 내용 끝";
const evidence =
  "불필요한 근거 머리말\n마감일 2026.11.03 23:59\n접수 종료\n" +
  "긴 자료 내용 꼬리말".repeat(100);
const source = {
  ...aiSource,
  source_type: "url",
  title: "현재 공고 제목",
  original_url: "https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=12345678",
  extracted_text: "회사명: 수정된 다른 회사",
};
const analysis = {
  ...readyAnalysis,
  input_text: snapshot,
  candidates: [
    {
      ...readyAnalysis.candidates[0],
      evidence_text: evidence,
    },
  ],
  warnings: [],
};

test("review opens the stored snapshot on demand and preserves candidate edits", async ({
  page,
}) => {
  const state = await mockAnalyses(page, [analysis], source);
  await login(page);
  await page.goto("/analyses/analysis-1");
  const summary = page.getByRole("region", { name: "자료 정보 요약" });
  await expect(summary).toContainText("현재 공고 제목");
  await expect(summary).toContainText("예시테크(주)");
  await expect(summary).not.toContainText("수정된 다른 회사");
  await expect(
    page.getByRole("link", { name: "자료 페이지 열기 ↗" }),
  ).toHaveAttribute("href", source.original_url);
  await expect(
    page.getByRole("heading", { name: "분석에 사용한 자료 내용" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "분석 자료 내용 보기", exact: true }),
  ).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator("main")).not.toContainText(
    "광고 메뉴 추천 공고 숨길 내용",
  );
  await expect(page.locator("main")).not.toContainText(
    "불필요한 전체 자료 내용 끝",
  );
  const displayed = page.locator(".candidate-evidence .analysis-text");
  await expect(displayed).toContainText("마감일 2026.11.03 23:59");
  await expect(displayed).not.toContainText("긴 자료 내용 꼬리말");
  expect((await displayed.innerText()).length).toBeLessThanOrEqual(242);
  await page
    .getByLabel("찾은 일정 1 제목", { exact: true })
    .fill("수정한 일정 제목");
  await page
    .getByRole("button", { name: "분석 자료 내용 보기", exact: true })
    .click();
  const stored = page.getByRole("region", { name: "저장된 분석 자료 내용" });
  await expect(stored).toContainText("불필요한 전체 자료 내용 끝");
  await expect(stored).not.toContainText("수정된 다른 회사");
  await expect(
    page.getByRole("heading", { name: "분석에 사용한 자료 내용" }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page
    .getByRole("button", { name: "분석 자료 내용 접기", exact: true })
    .click();
  await expect(stored).toHaveCount(0);
  await expect(
    page.getByLabel("찾은 일정 1 제목", { exact: true }),
  ).toHaveValue("수정한 일정 제목");
  await page
    .getByRole("button", { name: "검토 내용 저장", exact: true })
    .click();
  await expect(
    page.getByText("검토 내용을 저장했어요.", { exact: true }),
  ).toBeVisible();
  expect(state.analyses[0].input_text).toBe(snapshot);
  expect(state.analyses[0].candidates[0].evidence_text).toBe(evidence);
  await page
    .getByRole("button", { name: "선택한 1개 일정 등록", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "일정 등록 완료" }),
  ).toBeVisible();
  expect(state.deadlines[0].evidence_text).toBe(evidence);
  await page.reload();
  await expect(displayed).toContainText("마감일 2026.11.03 23:59");
  await expect(page.locator("main")).not.toContainText(
    "불필요한 전체 자료 내용 끝",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: test.info().outputPath("review-summary.png"),
    fullPage: true,
  });
});

test("failed analysis still shows snapshot company, without dumping source", async ({
  page,
}) => {
  await mockAnalyses(
    page,
    [
      {
        ...analysis,
        status: "failed",
        candidates: [],
        error_message: "ai_evidence_not_in_source",
      },
    ],
    source,
  );
  await login(page);
  await page.goto("/analyses/analysis-1");
  await expect(
    page.getByRole("region", { name: "자료 정보 요약" }),
  ).toContainText("예시테크(주)");
  await expect(page.getByRole("main").getByRole("alert")).toBeVisible();
  await expect(page.locator("main")).not.toContainText(
    "불필요한 전체 자료 내용 끝",
  );
});

test("source metadata failure does not prevent candidate approval", async ({
  page,
}) => {
  const state = await mockAnalyses(page, [analysis], source);
  await page.route("**/test-api/api/sources/ai-source", (route) =>
    route.fulfill({ status: 404, json: { detail: "Source not found" } }),
  );
  await login(page);
  await page.goto("/analyses/analysis-1");
  await expect(
    page.getByText(
      "자료 정보를 불러오지 못했어요. 일정 검토는 계속할 수 있어요.",
    ),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "선택한 1개 일정 등록", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "일정 등록 완료" }),
  ).toBeVisible();
  expect(state.deadlines).toHaveLength(1);
});

test("text source has no external link and unknown company is not invented", async ({
  page,
}) => {
  await mockAnalyses(page);
  await login(page);
  await page.goto("/analyses/analysis-1");
  await expect(
    page.getByRole("region", { name: "자료 정보 요약" }),
  ).toContainText("자료 내용에서 회사명을 확인하지 못했어요.");
  await expect(
    page.getByRole("link", { name: "자료 페이지 열기 ↗" }),
  ).toHaveCount(0);
});

test("unsafe source link is never rendered", async ({ page }) => {
  await mockAnalyses(page, [analysis], {
    ...source,
    original_url: "javascript:alert(1)",
  });
  await login(page);
  await page.goto("/analyses/analysis-1");
  await expect(
    page.getByRole("region", { name: "자료 정보 요약" }),
  ).toContainText("현재 공고 제목");
  await expect(
    page.getByRole("link", { name: "자료 페이지 열기 ↗" }),
  ).toHaveCount(0);
});

test("image analysis falls back to source file_metadata company_name when transcript omits label", async ({
  page,
}) => {
  const imageSource = {
    ...source,
    source_type: "image",
    title: "Amkor 채용연계 프로그램",
    original_url: null,
    extracted_text: "[ Amkor 채용연계 프로그램 선발 과정 ]\n서류접수: ‘26. 03. 31.(화) ~ 04. 12.(일) 23:59까지",
    file_metadata: {
      document_title: "Amkor 채용연계 프로그램",
      company_name: "앰코테크놀로지코리아",
      deadlines: ["2026-04-12T14:59:00Z"],
    },
  };
  const imageAnalysis = {
    ...analysis,
    model: "image:test-model",
    input_text: imageSource.extracted_text,
    warnings: [],
    candidates: [
      {
        ...analysis.candidates[0],
        title: "서류접수",
        due_at: "2026-04-12T23:59:00+09:00",
        evidence_text: "‘26. 03. 31.(화) ~ 04. 12.(일) 23:59까지",
      },
    ],
  };
  await mockAnalyses(page, [imageAnalysis], imageSource);
  await page.route("**/test-api/api/sources/*/image", (route) =>
    route.fulfill({ status: 404 }),
  );
  await login(page);
  await page.goto("/analyses/analysis-1");
  await expect(
    page.getByRole("region", { name: "자료 정보 요약" }),
  ).toContainText("앰코테크놀로지코리아");
});

test("pdf review ignores non-company modifier like 대졸 and uses file_metadata company_name", async ({
  page,
}) => {
  const pdfSource = {
    ...source,
    source_type: "pdf",
    title: "2026년 하반기 대졸 신입사원 채용",
    original_url: null,
    extracted_text:
      "2026년 하반기 대졸 신입사원 채용\n지원서 접수마감: 2026년 11월 8일까지",
    file_metadata: {
      document_title: "2026년 하반기 대졸 신입사원 채용",
      company_name: "신영자산운용",
      deadlines: ["2026-11-08T14:59:00Z"],
    },
  };
  const pdfAnalysis = {
    ...analysis,
    model: "pdf:local-v1",
    input_text: pdfSource.extracted_text,
    warnings: [],
    candidates: [
      {
        ...analysis.candidates[0],
        title: "신영자산운용 2026년 하반기 대졸 신입사원 채용",
        due_at: "2026-11-08T23:59:00+09:00",
        evidence_text: "2026년 11월 8일까지",
      },
    ],
  };
  await mockAnalyses(page, [pdfAnalysis], pdfSource);
  await login(page);
  await page.goto("/analyses/analysis-1");
  const summary = page.getByRole("region", { name: "자료 정보 요약" });
  await expect(summary).toContainText("신영자산운용");
  await expect(summary.locator("dd").nth(1)).not.toHaveText(/^대졸/);
});

test("review reloads source file_metadata when analysis finishes processing", async ({
  page,
}) => {
  let analysisPolls = 0;
  let sourceFetches = 0;
  let completed = false;
  const imageSource = {
    ...source,
    source_type: "image",
    title: "Amkor 채용연계 프로그램",
    original_url: null,
    extracted_text: null,
    file_metadata: null,
  };
  const readyImageText =
    "[ Amkor 채용연계 프로그램 선발 과정 ]\n서류접수: ‘26. 03. 31.(화) ~ 04. 12.(일) 23:59까지";
  const processingAnalysis = {
    ...analysis,
    model: "image:test-model",
    status: "processing" as const,
    input_text: "파일 분석 준비 중",
    candidates: [],
    warnings: [],
  };
  await mockAnalyses(page, [processingAnalysis], imageSource);
  await page.route("**/test-api/api/sources/*/image", (route) =>
    route.fulfill({ status: 404 }),
  );
  await page.route("**/test-api/api/sources/ai-source", (route) => {
    sourceFetches++;
    return route.fulfill({
      json: completed
        ? {
            ...imageSource,
            processing_status: "extracted",
            extracted_text: readyImageText,
            file_metadata: {
              document_title: "Amkor 채용연계 프로그램",
              company_name: "앰코테크놀로지코리아",
              deadlines: ["2026-04-12T14:59:00Z"],
            },
          }
        : imageSource,
    });
  });
  await page.route("**/test-api/api/ai-analyses/analysis-1", (route) => {
    analysisPolls++;
    if (analysisPolls >= 2) {
      completed = true;
      return route.fulfill({
        json: {
          ...processingAnalysis,
          status: "ready",
          input_text: readyImageText,
          candidates: [
            {
              ...analysis.candidates[0],
              title: "서류접수",
              due_at: "2026-04-12T23:59:00+09:00",
              evidence_text: "‘26. 03. 31.(화) ~ 04. 12.(일) 23:59까지",
            },
          ],
        },
      });
    }
    return route.fulfill({ json: processingAnalysis });
  });
  await login(page);
  await page.goto("/analyses/analysis-1");
  const summary = page.getByRole("region", { name: "자료 정보 요약" });
  await expect(summary).toContainText("앰코테크놀로지코리아");
  expect(sourceFetches).toBeGreaterThanOrEqual(2);
});

test("existing sejong and shinyoung pdf reviews display fixed company names even with stale file_metadata", async ({
  page,
}) => {
  const sejongSource = {
    ...source,
    source_type: "pdf",
    title: "세종로컬푸드_직원채용_공고.pdf",
    original_url: null,
    extracted_text:
      "농업회사법인 세종로컬푸드(주) 공고 제2025-062호 m 응시 자격 요건\n" +
      "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고 - 해외여행 및 건강상 결격 사유가 없는 자\n" +
      "2026.1.2.~1.10",
    file_metadata: {
      document_title: "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고",
      company_name: null,
      deadlines: ["2026-01-10T14:59:00Z"],
    },
  };
  const sejongAnalysis = {
    ...analysis,
    id: "analysis-sejong",
    model: "pdf:local-v1",
    input_text: sejongSource.extracted_text,
    warnings: [],
    candidates: [
      {
        ...analysis.candidates[0],
        title: "세종로컬푸드 (주) 2025년 제 6회 직원채용 공고",
        due_at: "2026-01-10T23:59:00+09:00",
        evidence_text: "2026.1.2.~1.10",
      },
    ],
  };
  await mockAnalyses(page, [sejongAnalysis], sejongSource);
  await login(page);
  await page.goto("/analyses/analysis-sejong");
  await expect(
    page.getByRole("region", { name: "자료 정보 요약" }),
  ).toContainText("세종로컬푸드(주)");

  const staleShinyoungSource = {
    ...source,
    source_type: "pdf",
    title: "2026년 하반기 대졸 신입사원 채용",
    original_url: null,
    extracted_text:
      "2026년 하반기 대졸 신입사원 채용\n" +
      "1996년 창립 이래 가치투자 철학을 일관되게 지켜온 대한민국 가치투자의 명가 신영자산운용에서 다음과 같이 신입직원을 모집하고자 합니다.\n" +
      "2026년 11월 8일",
    file_metadata: {
      document_title: "2026년 하반기 대졸 신입사원 채용",
      company_name: "대졸",
      deadlines: ["2026-11-08T14:59:00Z"],
    },
  };
  const staleShinyoungAnalysis = {
    ...analysis,
    id: "analysis-shinyoung",
    model: "pdf:local-v1",
    input_text: staleShinyoungSource.extracted_text,
    warnings: [],
    candidates: [
      {
        ...analysis.candidates[0],
        title: "2026년 하반기 대졸 신입사원 채용",
        due_at: "2026-11-08T23:59:00+09:00",
        evidence_text: "2026년 11월 8일",
      },
    ],
  };
  await mockAnalyses(page, [staleShinyoungAnalysis], staleShinyoungSource);
  await page.goto("/analyses/analysis-shinyoung");
  const shinyoungSummary = page.getByRole("region", { name: "자료 정보 요약" });
  await expect(shinyoungSummary).toContainText("신영자산운용");
  await expect(shinyoungSummary.locator("dd").nth(1)).not.toHaveText(/^대졸/);
});
