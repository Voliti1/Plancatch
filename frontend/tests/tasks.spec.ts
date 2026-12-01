import { test, expect, type Page } from "@playwright/test";
import { login, mockApi } from "./fixtures";
import type { Deadline } from "../types/api";
import type { Task } from "../types/task";

const deadline: Deadline = {
  id: "deadline-1",
  title: "최종 발표",
  due_at: "2026-10-10T00:00:00Z",
  safety_buffer_minutes: null,
  safe_due_at: null,
  source_id: null,
  deadline_type: null,
  description: null,
  confidence: null,
  evidence_text: null,
  is_confirmed: true,
  created_at: "2026-09-30T00:00:00Z",
  updated_at: "2026-09-30T00:00:00Z",
};
const seedTask: Task = {
  id: "seed-task",
  title: "기존 작업",
  deadline_id: "deadline-1",
  description: "첫 번째 줄\n두 번째 줄",
  estimated_minutes: 60,
  priority: 3,
  schedule_type: "flexible",
  earliest_start: "2026-10-01T00:00:45.123Z",
  latest_end: "2026-10-01T02:00:10.456Z",
  is_completed: false,
  completed_at: null,
  created_at: "2026-09-30T00:00:00Z",
  updated_at: "2026-09-30T00:00:00Z",
};
async function seed(
  page: Page,
  tasks: Task[] = [],
  deadlines: Deadline[] = [deadline],
) {
  await mockApi(page, [], { tasks, deadlines });
}

test("deadline-linked task creation, detail, cancellation, completion and deletion", async ({
  page,
}) => {
  await seed(
    page,
    [
      {
        ...seedTask,
        id: "unrelated",
        title: "다른 마감의 작업",
        deadline_id: "deadline-2",
      },
    ],
    [deadline, { ...deadline, id: "deadline-2", title: "다른 마감" }],
  );
  await login(page);
  await page.goto("/deadlines/deadline-1");
  await expect(
    page.getByText("연결된 할 일이 없어요", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "다른 마감의 작업", exact: true }),
  ).toHaveCount(0);
  await page.getByRole("link", { name: "＋ 할 일 등록", exact: true }).click();
  await expect(page.getByLabel("연결할 마감일", { exact: true })).toHaveValue(
    "deadline-1",
  );
  await page.getByLabel("작업명", { exact: true }).fill("발표 초안 작성");
  await page.getByLabel("예상 소요시간 (분, 선택)").fill("90");
  await page.getByLabel("우선순위", { exact: true }).selectOption("2");
  await page.getByLabel("작업 유형", { exact: true }).selectOption("fixed");
  await page
    .getByLabel("가능 시작 일시 (한국 시간, 선택)")
    .fill("2026-10-01T09:00");
  await page
    .getByLabel("최종 완료 일시 (한국 시간, 선택)")
    .fill("2026-10-01T11:00");
  await page.getByLabel("작업 설명 (선택)").fill("슬라이드 초안을 준비해요.");
  const create = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      new URL(request.url()).pathname.endsWith("/api/tasks"),
  );
  await page.getByRole("button", { name: "작업 등록", exact: true }).click();
  expect((await create).postDataJSON()).toEqual({
    google_reminders: { mode: "none", overrides: [] },
    title: "발표 초안 작성",
    deadline_id: "deadline-1",
    description: "슬라이드 초안을 준비해요.",
    estimated_minutes: 90,
    priority: 2,
    schedule_type: "fixed",
    earliest_start: "2026-10-01T00:00:00.000Z",
    latest_end: "2026-10-01T02:00:00.000Z",
    is_completed: false,
  });
  await expect(page).toHaveURL(/\/tasks\/task-1$/);
  await page.getByRole("button", { name: "일정 수정", exact: true }).click();
  await page.getByLabel("일정명", { exact: true }).fill("취소할 수정");
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "취소", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "발표 초안 작성", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "완료 처리", exact: true }),
  ).toBeEnabled();
  await page.getByText("상세 정보", { exact: true }).click();
  await page.getByRole("link", { name: "연결된 마감일 보기" }).click();
  await expect(
    page.getByRole("link", { name: "발표 초안 작성", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "다른 마감의 작업", exact: true }),
  ).toHaveCount(0);
  const complete = page.waitForRequest(
    (request) => request.method() === "PATCH",
  );
  await page
    .getByRole("button", { name: "발표 초안 작성 완료 처리", exact: true })
    .click();
  expect((await complete).postDataJSON()).toEqual({ is_completed: true });
  const reopen = page.waitForRequest((request) => request.method() === "PATCH");
  await page
    .getByRole("button", { name: "발표 초안 작성 미완료로 변경", exact: true })
    .click();
  expect((await reopen).postDataJSON()).toEqual({ is_completed: false });
  await expect(
    page.getByRole("button", { name: "발표 초안 작성 완료 처리", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "발표 초안 작성", exact: true }).click();
  await page.getByRole("button", { name: "일정 삭제", exact: true }).click();
  await page.getByRole("button", { name: "취소", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "발표 초안 작성", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "일정 삭제", exact: true }).click();
  await page.getByRole("button", { name: "삭제 확인", exact: true }).click();
  await expect(page).toHaveURL(/\/deadlines$/);
  await expect(
    page.getByRole("link", { name: "발표 초안 작성", exact: true }),
  ).toHaveCount(0);
  await expect(
    page
      .locator(".schedule-rows")
      .getByRole("link")
      .filter({ hasText: "다른 마감의 작업" }),
  ).toBeVisible();
});

test("task editing preserves time precision and supports clearing optional fields", async ({
  page,
}) => {
  await seed(page, [seedTask]);
  await login(page);
  await page.goto("/tasks/seed-task");
  await page.getByRole("button", { name: "일정 수정", exact: true }).click();
  await page.getByLabel("일정명", { exact: true }).fill("제목만 변경");
  const update = page.waitForRequest((request) => request.method() === "PATCH");
  await page.getByRole("button", { name: "변경 사항 저장" }).click();
  const payload = (await update).postDataJSON();
  expect(payload.earliest_start).toBe(seedTask.earliest_start);
  expect(payload.latest_end).toBe(seedTask.latest_end);
  await expect(page.getByText("변경 사항을 저장했어요.")).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "제목만 변경", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: test.info().outputPath("task-detail.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.getByRole("button", { name: "일정 수정", exact: true }).click();
  await page.getByLabel("시작 일시", { exact: true }).fill("2026-11-07T23:30");
  const end = page.getByLabel("종료 일시", { exact: true });
  await expect(end).toHaveValue("2026-11-08T00:30");
  await page.getByLabel("예상 소요시간 (분, 선택)").fill("45");
  await expect(end).toHaveValue("2026-11-08T00:15");
  await end.fill("2026-11-08T00:45");
  const reschedule = page.waitForRequest(
    (request) => request.method() === "PATCH",
  );
  await page.getByRole("button", { name: "변경 사항 저장" }).click();
  expect((await reschedule).postDataJSON()).toMatchObject({
    estimated_minutes: 45,
    earliest_start: "2026-11-07T14:30:00.000Z",
    latest_end: "2026-11-07T15:45:00.000Z",
  });
  await page.getByRole("button", { name: "일정 수정", exact: true }).click();
  await page.getByText("상세 설정", { exact: true }).click();
  await page.getByLabel("연결할 마감일", { exact: true }).selectOption("");
  await page.getByLabel("예상 소요시간 (분, 선택)").fill("");
  await page.getByLabel("시작 일시", { exact: true }).fill("");
  await page.getByLabel("종료 일시", { exact: true }).fill("");
  await page.getByLabel("메모 (선택)").fill("");
  const clear = page.waitForRequest((request) => request.method() === "PATCH");
  await page.getByRole("button", { name: "변경 사항 저장" }).click();
  expect((await clear).postDataJSON()).toMatchObject({
    deadline_id: null,
    estimated_minutes: null,
    earliest_start: null,
    latest_end: null,
    description: null,
  });
  await expect(page.getByText("변경 사항을 저장했어요.")).toBeVisible();
  await page.reload();
  await page.getByText("상세 정보", { exact: true }).click();
  await expect(page.getByText("연결된 마감일이 없어요.")).toBeVisible();
});

test("list filters, pagination and completion update refresh matching results", async ({
  page,
}) => {
  const tasks = Array.from({ length: 52 }, (_, index) => ({
    ...seedTask,
    id: `page-task-${index}`,
    title: `페이지 작업 ${index}`,
    is_completed: index === 51,
    completed_at: index === 51 ? "2026-09-30T01:00:00Z" : null,
    schedule_type: index === 51 ? ("fixed" as const) : ("flexible" as const),
  }));
  await seed(page, tasks);
  await login(page);
  await page
    .getByRole("link", { name: "+ 새 일정 등록하기", exact: true })
    .click();
  await page
    .getByRole("tab", { name: "직접 일정 만들기", exact: true })
    .click();
  await page
    .getByRole("link", { name: "등록한 일정 보기 →", exact: true })
    .click();
  await expect(page).toHaveURL(/\/deadlines$/);
  await page.goto("/tasks");
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "페이지 작업 50", exact: true }),
  ).toBeVisible();
  await page.getByLabel("완료 상태", { exact: true }).selectOption("true");
  await expect(page.getByText("1 페이지", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("link", { name: "페이지 작업 51", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "페이지 작업 50", exact: true }),
  ).toHaveCount(0);
  await page.getByLabel("작업 유형", { exact: true }).selectOption("fixed");
  await page
    .getByRole("button", { name: "페이지 작업 51 미완료로 변경", exact: true })
    .click();
  await expect(
    page.getByText("표시할 작업이 없어요", { exact: true }),
  ).toBeVisible();
  await page.getByLabel("완료 상태", { exact: true }).selectOption("false");
  await expect(
    page.getByRole("link", { name: "페이지 작업 51", exact: true }),
  ).toBeVisible();
  await page.screenshot({
    path: test.info().outputPath("task-list.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
});

test("deadline choices load all pages and invalid task input keeps the form", async ({
  page,
}) => {
  const deadlines = Array.from({ length: 101 }, (_, index) => ({
    ...deadline,
    id: `deadline-option-${index}`,
    title: `마감 ${index}`,
  }));
  await seed(page, [], deadlines);
  await login(page);
  await page.goto("/tasks/new");
  await page
    .getByLabel("연결할 마감일", { exact: true })
    .selectOption("deadline-option-100");
  await page.getByLabel("작업명", { exact: true }).fill("   ");
  await page.getByRole("button", { name: "작업 등록", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "작업명을 입력해 주세요." }),
  ).toBeVisible();
  await page.getByLabel("작업명", { exact: true }).fill("기간 검증");
  await page
    .getByLabel("가능 시작 일시 (한국 시간, 선택)")
    .fill("2026-10-01T11:00");
  await page
    .getByLabel("최종 완료 일시 (한국 시간, 선택)")
    .fill("2026-10-01T10:00");
  await page.getByRole("button", { name: "작업 등록", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({
      hasText: "최종 완료 일시는 가능 시작 일시보다 늦어야 해요.",
    }),
  ).toBeVisible();
  await expect(page.getByLabel("작업명", { exact: true })).toHaveValue(
    "기간 검증",
  );
  await page.getByLabel("최종 완료 일시 (한국 시간, 선택)").fill("");
  await page.getByRole("button", { name: "작업 등록", exact: true }).click();
  await expect(page).toHaveURL(/\/tasks\/task-1$/);
  await page.getByText("상세 정보", { exact: true }).click();
  await expect(page.getByText("연결된 마감일 보기 →")).toBeVisible();
});

test("save failures preserve values and completion stays available; deletion conflict is explained", async ({
  page,
}) => {
  await seed(page, [seedTask]);
  await login(page);
  await page.goto("/tasks/seed-task");
  await page.route("**/test-api/api/tasks/seed-task", (route) =>
    route.request().method() === "PATCH"
      ? route.fulfill({ status: 500, json: { detail: "작업 저장 실패" } })
      : route.fallback(),
  );
  await expect(
    page.getByRole("button", { name: "완료 처리", exact: true }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "일정 수정", exact: true }).click();
  await page.getByLabel("일정명", { exact: true }).fill("유지할 입력");
  await page.getByRole("button", { name: "변경 사항 저장" }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "작업 저장 실패" }),
  ).toBeVisible();
  await expect(page.getByLabel("일정명", { exact: true })).toHaveValue(
    "유지할 입력",
  );
  await page.unroute("**/test-api/api/tasks/seed-task");
  await page.getByRole("button", { name: "변경 사항 저장" }).click();
  await expect(page.getByText("변경 사항을 저장했어요.")).toBeVisible();
  await page.route("**/test-api/api/tasks/seed-task", (route) =>
    route.request().method() === "DELETE"
      ? route.fulfill({
          status: 409,
          json: {
            detail:
              "Synchronize linked calendar events before deleting this task",
          },
        })
      : route.fallback(),
  );
  await page.getByRole("button", { name: "일정 삭제", exact: true }).click();
  await page.getByRole("button", { name: "삭제 확인", exact: true }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "연결된 캘린더 일정이 있어 삭제할 수 없어요." }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/tasks\/seed-task$/);
  await page.unroute("**/test-api/api/tasks/seed-task");
  await page.getByRole("button", { name: "삭제 확인", exact: true }).click();
  await expect(page).toHaveURL(/\/deadlines$/);
  await expect(page.locator(".schedule-rows")).not.toContainText(
    seedTask.title,
  );
  await expect(page.locator(".schedule-rows")).toContainText(deadline.title);
});

test("task routes protect access and show missing record, API retry and expiration", async ({
  page,
}) => {
  await seed(page, [seedTask]);
  await page.goto("/tasks/new");
  await expect(page).toHaveURL(/\/login$/);
  await login(page);
  await page.goto("/tasks/missing");
  await expect(
    page.getByRole("alert").filter({ hasText: "작업을 찾을 수 없어요." }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "← 마감일·할 일 목록", exact: true })
    .click();
  await expect(page).toHaveURL(/\/deadlines$/);
  await expect(page.locator(".schedule-rows")).toContainText("기존 작업");
  await page.goto("/tasks");
  await expect(
    page.getByRole("link", { name: "기존 작업", exact: true }),
  ).toBeVisible();
  await page.route("**/test-api/api/tasks?**", (route) =>
    route.fulfill({ status: 500, json: { detail: "작업 목록 오류" } }),
  );
  await page.reload();
  await expect(
    page.getByRole("alert").filter({ hasText: "작업 목록 오류" }),
  ).toBeVisible();
  await page.unroute("**/test-api/api/tasks?**");
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(
    page.getByRole("link", { name: "기존 작업", exact: true }),
  ).toBeVisible();
  await page.route("**/test-api/api/tasks/seed-task", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthorized" } }),
  );
  await page.goto("/tasks/seed-task");
  await expect(page).toHaveURL(/\/login$/);
  expect(
    await page.evaluate(() => sessionStorage.getItem("plancatch.access_token")),
  ).toBeNull();
});

test("deadline option error blocks submit and retries without losing task input", async ({
  page,
}) => {
  await seed(page);
  await login(page);
  await page.route("**/test-api/api/deadlines?**", (route) =>
    route.fulfill({ status: 500, json: { detail: "마감일 조회 실패" } }),
  );
  await page.goto("/tasks/new");
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "마감일 목록을 불러오지 못했어요." }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "작업 등록", exact: true }),
  ).toBeDisabled();
  await page.unroute("**/test-api/api/deadlines?**");
  await page.getByRole("button", { name: "다시 시도", exact: true }).click();
  await page.getByLabel("작업명", { exact: true }).fill("연결 없는 작업");
  await page.screenshot({
    path: test.info().outputPath("task-form.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  await page.getByRole("button", { name: "작업 등록", exact: true }).click();
  await expect(page).toHaveURL(/\/tasks\/task-1$/);
  await page.getByText("상세 정보", { exact: true }).click();
  await expect(page.getByText("연결된 마감일이 없어요.")).toBeVisible();
});

test("task list and detail render Korean priority badges and support sorting by priority", async ({
  page,
}) => {
  await seed(page, [
    { ...seedTask, id: "t-low", title: "낮은 작업", priority: 2 },
    { ...seedTask, id: "t-high", title: "높은 작업", priority: 4 },
    { ...seedTask, id: "t-top", title: "매우 높은 작업", priority: 5 },
    {
      ...seedTask,
      id: "t-done",
      title: "완료된 최고 작업",
      priority: 5,
      is_completed: true,
      completed_at: "2026-09-30T01:00:00Z",
    },
  ]);
  await login(page);
  await page.goto("/tasks");
  await expect(page.locator(".task-rows .priority-badge")).toHaveText([
    "낮음",
    "높음",
    "매우 높음",
    "매우 높음",
  ]);
  await page.getByLabel("정렬 기준", { exact: true }).selectOption("priority");
  await expect(page.locator(".task-rows .task-title")).toHaveText([
    "매우 높은 작업",
    "높은 작업",
    "낮은 작업",
    "완료된 최고 작업",
  ]);
  await page.getByRole("link", { name: "매우 높은 작업", exact: true }).click();
  await expect(page.locator(".detail-badges .priority-badge")).toHaveText("매우 높음");
  await page.getByText("상세 정보", { exact: true }).click();
  await expect(page.locator(".schedule-extra-details .priority-badge")).toHaveText(
    "매우 높음",
  );
});
