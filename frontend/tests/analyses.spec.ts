import { test, expect } from "@playwright/test";
import { login } from "./fixtures";
import { aiSource, mockAnalyses, readyAnalysis } from "./analysis-fixtures";

test("consent, analysis polling, full candidate save and selected approval persist", async ({
  page,
}) => {
  const state = await mockAnalyses(page, []);
  state.finish = false;
  await login(page);
  await page.clock.install();
  await page.goto("/sources/ai-source");
  const start = page.getByRole("button", { name: "AI 분석 시작", exact: true });
  await expect(start).toBeDisabled();
  expect(state.starts).toBe(0);
  await page
    .getByRole("checkbox", {
      name: "마감일을 찾기 위해 이 글 내용 전체를 AI(구글 Gemini)에 보내 분석하는 데 동의해요.",
      exact: true,
    })
    .check();
  await start.evaluate((button: HTMLButtonElement) => {
    button.click();
    button.click();
  });
  await expect(page).toHaveURL(/\/analyses\/analysis-1$/);
  await expect(page.getByText("AI 분석 중", { exact: true })).toBeVisible();
  state.finish = true;
  await page.clock.fastForward(2001);
  await expect(page.getByText("검토 대기", { exact: true })).toBeVisible();
  const finishedReads = state.reads;
  await page.clock.fastForward(10000);
  expect(state.reads).toBe(finishedReads);
  expect(state.starts).toBe(1);
  await expect(
    page.getByRole("region", { name: "분석 주의사항" }),
  ).toContainText("발표 날짜");
  await page
    .getByLabel("찾은 마감일 1 제목", { exact: true })
    .fill("[테스트] 보고서 수정");
  await page
    .getByRole("checkbox", { name: "등록할 일정에 포함 1", exact: true })
    .uncheck();
  await page
    .getByRole("checkbox", { name: "등록할 일정에 포함 2", exact: true })
    .check();
  await page
    .getByLabel("찾은 마감일 2 마감일 (한국 시간)", { exact: true })
    .fill("2026-10-03T18:00");
  await expect(
    page.getByRole("button", { name: "선택한 1개 일정 등록", exact: true }),
  ).toBeEnabled();
  const save = page.waitForRequest((request) => request.method() === "PATCH");
  await page
    .getByRole("button", { name: "검토 내용 저장", exact: true })
    .click();
  const payload = (await save).postDataJSON();
  expect(payload.revision).toBe(1);
  expect(payload.candidates).toHaveLength(2);
  expect(payload.candidates[0].due_at).toBe(readyAnalysis.candidates[0].due_at);
  expect(payload.candidates[0].selected).toBe(false);
  expect(payload.candidates[1].due_at).toBe("2026-10-03T09:00:00.000Z");
  await expect(
    page.getByText("검토 내용을 저장했어요.", { exact: true }),
  ).toBeVisible();
  expect(state.deadlines).toHaveLength(0);
  await page.screenshot({
    path: test.info().outputPath("ai-review.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  const approval = page.waitForRequest((request) =>
    request.url().endsWith("/approve"),
  );
  await page
    .getByRole("button", { name: "선택한 1개 일정 등록", exact: true })
    .click();
  expect((await approval).postDataJSON()).toEqual({ revision: 2 });
  await expect(
    page.getByRole("heading", { name: "마감일 등록 완료", exact: true }),
  ).toBeVisible();
  expect(state.deadlines).toHaveLength(1);
  expect(state.deadlines[0].title).toBe("[테스트] 발표");
  await page.reload();
  await expect(page.getByText("승인 완료", { exact: true })).toBeVisible();
  expect(state.deadlines).toHaveLength(1);
  await page
    .getByRole("link", { name: "생성된 마감일 1 보기 →", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "[테스트] 발표", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "[테스트] 발표", exact: true }),
  ).toBeVisible();
});

test("save failure and revision conflict preserve input until explicit reload", async ({
  page,
}) => {
  const state = await mockAnalyses(page);
  await login(page);
  await page.goto("/analyses/analysis-1");
  await page
    .getByLabel("찾은 마감일 1 제목", { exact: true })
    .fill("[테스트] 유지할 입력");
  await page.route("**/test-api/api/ai-analyses/analysis-1", (route) =>
    route.request().method() === "PATCH"
      ? route.fulfill({ status: 500, json: { detail: "테스트 저장 실패" } })
      : route.fallback(),
  );
  await page
    .getByRole("button", { name: "검토 내용 저장", exact: true })
    .click();
  await expect(
    page.getByRole("alert").filter({ hasText: "테스트 저장 실패" }),
  ).toBeVisible();
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveValue("[테스트] 유지할 입력");
  await page.unroute("**/test-api/api/ai-analyses/analysis-1");
  state.analyses[0].revision = 2;
  state.analyses[0].candidates[0].title = "[테스트] 서버 최신 제목";
  await page
    .getByRole("button", { name: "검토 내용 저장", exact: true })
    .click();
  await expect(
    page.getByRole("alert").filter({ hasText: "버전이 바뀌었어요" }),
  ).toBeVisible();
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveValue("[테스트] 유지할 입력");
  await page
    .getByRole("button", { name: "최신 결과 불러오기", exact: true })
    .click();
  await page.getByRole("button", { name: "계속 수정", exact: true }).click();
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveValue("[테스트] 유지할 입력");
  await page
    .getByRole("button", { name: "최신 결과 불러오기", exact: true })
    .click();
  await page
    .getByRole("button", { name: "입력을 버리고 불러오기", exact: true })
    .click();
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveValue("[테스트] 서버 최신 제목");
  await expect(page.getByText("최신 결과를 불러왔어요.")).toBeVisible();
});

test("changed source blocks approval and leaves result visible", async ({
  page,
}) => {
  const state = await mockAnalyses(page);
  state.sourceChanged = true;
  await login(page);
  await page.goto("/analyses/analysis-1");
  await page
    .getByRole("button", { name: "선택한 1개 일정 등록", exact: true })
    .click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "자료 내용이 변경되어 승인할 수 없어요" }),
  ).toBeVisible();
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveValue(readyAnalysis.candidates[0].title);
  expect(state.deadlines).toHaveLength(0);
});

test("empty result and ambiguous date can be rejected without creating deadlines", async ({
  page,
}) => {
  const empty = { ...readyAnalysis, candidates: [] };
  const state = await mockAnalyses(page, [empty]);
  await login(page);
  await page.goto("/analyses/analysis-1");
  await expect(
    page.getByText(
      "찾은 마감일이 없어요. 자료 내용과 주의사항을 확인해 주세요.",
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "선택한 0개 일정 등록", exact: true }),
  ).toBeDisabled();
  await page.getByRole("button", { name: "전체 거부", exact: true }).click();
  await page.getByRole("button", { name: "거부 취소", exact: true }).click();
  expect(state.analyses[0].status).toBe("ready");
  const reject = page.waitForRequest((request) =>
    request.url().endsWith("/reject"),
  );
  await page.getByRole("button", { name: "전체 거부", exact: true }).click();
  await page
    .getByRole("button", { name: "전체 거부 확인", exact: true })
    .click();
  expect((await reject).postDataJSON()).toEqual({ revision: 1 });
  await expect(
    page.getByText(
      "분석 결과를 전체 거부했어요. 이 분석으로 생성된 마감일은 없어요.",
    ),
  ).toBeVisible();
  expect(state.deadlines).toHaveLength(0);
  await page.reload();
  await expect(page.getByText("전체 거부", { exact: true })).toBeVisible();
});

test("capacity and missing AI configuration do not clear consent or invent results", async ({
  page,
}) => {
  const state = await mockAnalyses(page, []);
  await login(page);
  await page.goto("/sources/ai-source");
  await page.getByRole("checkbox", { name: /AI\(구글 Gemini\)/ }).check();
  await page.route("**/test-api/api/sources/ai-source/ai-analyses", (route) =>
    route.fulfill({ status: 503, json: { detail: "ai_not_configured" } }),
  );
  await page.getByRole("button", { name: "AI 분석 시작", exact: true }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "지금은 AI 분석을 사용할 수 없어요" }),
  ).toBeVisible();
  await expect(
    page.getByRole("checkbox", { name: /AI\(구글 Gemini\)/ }),
  ).toBeChecked();
  await page.unroute("**/test-api/api/sources/ai-source/ai-analyses");
  await page.route("**/test-api/api/sources/ai-source/ai-analyses", (route) =>
    route.fulfill({
      status: 429,
      json: { detail: "AI capacity reached; retry later" },
    }),
  );
  await page.getByRole("button", { name: "AI 분석 시작", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "처리 용량" }),
  ).toBeVisible();
  expect(state.starts).toBe(0);
});

test("oversized input is blocked and changed extraction requires fresh consent", async ({
  page,
}) => {
  await mockAnalyses(page, [], {
    ...aiSource,
    extracted_text: "가".repeat(40001),
  });
  await login(page);
  await page.goto("/sources/ai-source");
  await expect(
    page.getByRole("alert").filter({ hasText: "40,000자를 초과" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "AI 분석 시작", exact: true }),
  ).toBeDisabled();
  await page.route("**/test-api/api/sources/ai-source", (route) =>
    route.fulfill({ json: aiSource }),
  );
  await page.reload();
  await page.getByRole("checkbox", { name: /AI\(구글 Gemini\)/ }).check();
  await page.route("**/test-api/api/sources/ai-source/analyze", (route) =>
    route.fulfill({
      status: 202,
      json: {
        ...aiSource,
        processing_status: "processing",
        extracted_text: null,
      },
    }),
  );
  await page.route("**/test-api/api/sources/ai-source", (route) =>
    route.fulfill({
      json: {
        ...aiSource,
        extracted_text: "[테스트] 새로 추출한 자료 내용이에요.",
      },
    }),
  );
  await page
    .getByRole("button", { name: "내용 다시 불러오기", exact: true })
    .click();
  await expect(page.locator(".source-content-dialog .source-text")).toHaveText(
    "[테스트] 새로 추출한 자료 내용이에요.",
  );
  await page.getByRole("button", { name: "자세히 보기", exact: true }).click();
  await expect(
    page
      .getByRole("dialog")
      .getByText("[테스트] 새로 추출한 자료 내용이에요.", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "자세히 보기 닫기" }).click();
  await expect(
    page.getByRole("checkbox", { name: /AI\(구글 Gemini\)/ }),
  ).not.toBeChecked();
  await expect(
    page.getByRole("button", { name: "AI 분석 시작", exact: true }),
  ).toBeDisabled();
});

test("AI polling stops on timeout, terminal failure and page exit", async ({
  page,
}) => {
  const state = await mockAnalyses(page, [
    { ...readyAnalysis, status: "processing", candidates: [] },
  ]);
  state.finish = false;
  await login(page);
  await page.clock.install();
  await page.goto("/analyses/analysis-1");
  await expect(page.getByText("AI 분석 중", { exact: true })).toBeVisible();
  await page.clock.fastForward(91000);
  await expect(
    page.getByRole("alert").filter({ hasText: "자동 조회를 중단했어요" }),
  ).toBeVisible();
  const stopped = state.reads;
  await page.clock.fastForward(10000);
  expect(state.reads).toBe(stopped);
  state.analyses[0].status = "failed";
  state.analyses[0].error_message = "ai_invalid_result";
  await page.getByRole("button", { name: "다시 시도", exact: true }).click();
  await page.clock.fastForward(2001);
  await expect(
    page.getByRole("alert").filter({ hasText: "AI 결과를 검증하지 못했어요" }),
  ).toBeVisible();
  const failed = state.reads;
  await page.clock.fastForward(10000);
  expect(state.reads).toBe(failed);
  state.analyses[0].status = "processing";
  await page.reload();
  await expect(page.getByText("AI 분석 중", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "← 자료 상세", exact: true }).click();
  await expect(page).toHaveURL(/\/sources\/ai-source$/);
  const exited = state.reads;
  await page.clock.fastForward(10000);
  expect(state.reads).toBe(exited);
});

test("analysis missing record and login expiration follow existing protection", async ({
  page,
}) => {
  await mockAnalyses(page);
  await page.goto("/analyses/analysis-1");
  await expect(page).toHaveURL(/\/login$/);
  await login(page);
  await page.goto("/analyses/missing");
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "자료 또는 분석을 찾을 수 없어요" }),
  ).toBeVisible();
  await page.route("**/test-api/api/ai-analyses/analysis-1", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthorized" } }),
  );
  await page.goto("/analyses/analysis-1");
  await expect(page).toHaveURL(/\/login$/);
  expect(
    await page.evaluate(() => sessionStorage.getItem("plancatch.access_token")),
  ).toBeNull();
});

test("history pagination and approved results stay read-only", async ({
  page,
}) => {
  const history = Array.from({ length: 11 }, (_, index) => ({
    ...readyAnalysis,
    id: `history-${index}`,
    status: "approved" as const,
    created_at: `2026-09-${String(30 - index).padStart(2, "0")}T00:00:00Z`,
    approved_deadline_ids: [`deadline-history-${index}`],
  }));
  await mockAnalyses(page, history);
  await login(page);
  await page.goto("/sources/ai-source");
  await page.getByRole("button", { name: "다음 기록", exact: true }).click();
  await expect(
    page.getByRole("link", {
      name: "2026. 9. 20. 오전 9:00 · 승인 완료 →",
      exact: true,
    }),
  ).toBeVisible();
  await page
    .getByRole("link", {
      name: "2026. 9. 20. 오전 9:00 · 승인 완료 →",
      exact: true,
    })
    .click();
  await expect(page).toHaveURL(/\/analyses\/history-10$/);
  await expect(
    page.getByRole("button", { name: /승인|전체 거부|검토 내용 저장/ }),
  ).toHaveCount(0);
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("link", { name: "생성된 마감일 1 보기 →", exact: true }),
  ).toBeVisible();
});

test("missing dates, blank titles and 422 validation keep review input", async ({
  page,
}) => {
  const state = await mockAnalyses(page);
  await login(page);
  await page.goto("/analyses/analysis-1");
  await page
    .getByRole("checkbox", { name: "등록할 일정에 포함 2", exact: true })
    .check();
  await expect(
    page.getByRole("button", { name: "선택한 2개 일정 등록", exact: true }),
  ).toBeDisabled();
  await page.getByLabel("찾은 마감일 1 제목", { exact: true }).fill("   ");
  await page
    .getByRole("button", { name: "검토 내용 저장", exact: true })
    .click();
  await expect(
    page.getByRole("alert").filter({ hasText: "제외한 항목도 제목" }),
  ).toBeVisible();
  expect(state.analyses[0].revision).toBe(1);
  await page
    .getByLabel("찾은 마감일 1 제목", { exact: true })
    .fill("[테스트] 검증할 제목");
  await page.route("**/test-api/api/ai-analyses/analysis-1", (route) =>
    route.request().method() === "PATCH"
      ? route.fulfill({
          status: 422,
          json: { detail: "Invalid candidate input" },
        })
      : route.fallback(),
  );
  await page
    .getByRole("button", { name: "검토 내용 저장", exact: true })
    .click();
  await expect(
    page.getByRole("alert").filter({ hasText: "입력값을 확인해 주세요" }),
  ).toBeVisible();
  await expect(
    page.getByLabel("찾은 마감일 1 제목", { exact: true }),
  ).toHaveValue("[테스트] 검증할 제목");
  await expect(
    page.getByRole("checkbox", { name: "등록할 일정에 포함 2", exact: true }),
  ).toBeChecked();
  expect(state.deadlines).toHaveLength(0);
});

test("structured event candidate shows start/end times, duration notice, and approves into task", async ({
  page,
}) => {
  const eventSource = {
    ...aiSource,
    id: "event-source",
    title: "시험 안내",
    original_text:
      "11월 23일(월) 시험 안내\n- 시험 날짜: 11월 23일(월)\n- 시험 시간: 오전 9시\n- 시험 시간: 60분 (1시간)",
    extracted_text:
      "11월 23일(월) 시험 안내\n- 시험 날짜: 11월 23일(월)\n- 시험 시간: 오전 9시\n- 시험 시간: 60분 (1시간)",
  };
  const eventAnalysis = {
    ...structuredClone(readyAnalysis),
    id: "event-analysis-1",
    source_id: eventSource.id,
    input_text: eventSource.extracted_text,
    warnings: [],
    approved_deadline_ids: [],
    approved_task_ids: [],
    candidates: [
      {
        id: "event-candidate-1",
        title: "시험 안내",
        due_at: "2026-11-23T09:00:00+09:00",
        description: null,
        evidence_text:
          "- 시험 날짜: 11월 23일(월)\n- 시험 시간: 오전 9시\n- 시험 시간: 60분 (1시간)",
        confidence: 0.9,
        selected: true,
        entry_kind: "event" as const,
        start_at: "2026-11-23T09:00:00+09:00",
        end_at: "2026-11-23T10:00:00+09:00",
        duration_minutes: 60,
      },
    ],
  };
  const state = await mockAnalyses(page, [eventAnalysis], eventSource);
  await login(page);
  await page.goto("/analyses/event-analysis-1");
  await expect(
    page.getByRole("heading", { name: "찾은 일정", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByLabel("찾은 일정 1 시작 시간 (한국 시간)", { exact: true }),
  ).toHaveValue("2026-11-23T09:00");
  await expect(
    page.getByLabel("찾은 일정 1 종료 시간 (한국 시간)", { exact: true }),
  ).toHaveValue("2026-11-23T10:00");
  await expect(
    page.getByText("진행 시간 60분 기준으로 종료 시간을 자동으로 계산했어요."),
  ).toBeVisible();

  await page
    .getByLabel("찾은 일정 1 종료 시간 (한국 시간)", { exact: true })
    .fill("2026-11-23T10:30");
  const patchReq = page.waitForRequest((req) => req.method() === "PATCH");
  await page
    .getByRole("button", { name: "선택한 1개 일정 등록", exact: true })
    .click();
  const patchBody = (await patchReq).postDataJSON();
  expect(patchBody.candidates[0].entry_kind).toBe("event");
  expect(patchBody.candidates[0].duration_minutes).toBe(90);

  await expect(
    page.getByRole("heading", { name: "일정 등록 완료", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "생성된 일정 1 보기 →", exact: true }),
  ).toHaveAttribute("href", "/tasks/approved-task-1");
  expect(state.deadlines).toHaveLength(0);
});
