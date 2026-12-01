import { expect, test, type Page } from "@playwright/test";
import { login, mockApi } from "./fixtures";

const task = {
  id: "replace-task",
  title: "다시 시간 등록할 보고서",
  sort_at: "2026-11-18T09:00:00Z",
  deadline_id: null,
  estimated_minutes: 60,
  priority: 3,
  schedule_type: "flexible",
  earliest_start: null,
  latest_end: null,
  is_completed: false,
};
function plan() {
  return {
    id: "replace-plan",
    request: {
      start_at: "2026-11-15T15:00:00Z",
      end_at: "2026-11-16T15:00:00Z",
      include_google: true,
    },
    blocks: [
      {
        id: "new-block",
        task_id: task.id,
        title: task.title,
        start_at: "2026-11-16T00:00:00Z",
        end_at: "2026-11-16T01:00:00Z",
      },
    ],
    details: {
      replace_existing: true,
      replaced_blocks: [
        {
          id: "old-block",
          task_id: task.id,
          title: task.title,
          start_at: "2026-11-17T03:00:00Z",
          end_at: "2026-11-17T04:00:00Z",
        },
      ],
      blocked: false,
      warnings: [],
      google_state: "not_connected",
      unplaced: [],
      tasks: [
        {
          id: task.id,
          title: task.title,
          minutes: 60,
          limit: "2026-11-18T09:00:00Z",
          priority: 3,
          uses_safety_deadline: false,
        },
      ],
    },
    expires_at: "2099-11-10T00:00:00Z",
    approved_at: null as string | null,
    approved_event_ids: [] as string[],
  };
}
async function open(page: Page, deepLink = false) {
  await mockApi(page);
  await login(page);
  await page.route("**/test-api/api/scheduling/tasks?*", (r) =>
    r.fulfill({
      json: {
        entries:
          new URL(r.request().url()).searchParams.get("replace_existing") ===
          "true"
            ? [task]
            : [],
        has_more: false,
      },
    }),
  );
  await page.goto(deepLink ? "/planning?mode=replan" : "/planning");
  if (!deepLink)
    await page
      .getByRole("button", { name: "저장한 시간 다시 정하기", exact: true })
      .click();
  await expect(
    page.getByRole("button", { name: "저장한 시간 다시 정하기", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("checkbox", { name: /다시 시간 등록할 보고서/ }).check();
  await page.getByText("추천 조건", { exact: true }).click();
  await page.getByLabel("추천 기간 시작일", { exact: true }).fill("2026-11-16");
  await page.getByLabel("추천 기간 종료일", { exact: true }).fill("2026-11-16");
}

test("replacement compares old and new times and only explicit approval sends a replacement", async ({
  page,
}) => {
  await open(page);
  let previews = 0,
    approvals = 0,
    legacyWrites = 0;
  const current = plan();
  page.on("request", (r) => {
    if (r.method() !== "GET" && r.url().includes("/api/scheduled-events"))
      legacyWrites++;
  });
  await page.route("**/test-api/api/scheduling/preview", (r) => {
    previews++;
    expect(r.request().postDataJSON()).toMatchObject({
      task_ids: [task.id],
      replace_existing: true,
    });
    return r.fulfill({ status: 201, json: current });
  });
  await page.route(
    "**/test-api/api/scheduling/plans/replace-plan/approve",
    (r) => {
      approvals++;
      expect(r.request().postDataJSON().blocks).toHaveLength(1);
      current.approved_at = "2026-11-10T03:00:00Z";
      current.approved_event_ids = ["new-block"];
      return r.fulfill({ json: current });
    },
  );
  await page
    .getByRole("button", { name: "새 시간 추천 보기", exact: true })
    .click();
  const result = page.getByRole("region", {
    name: "추천 시간 미리보기",
    exact: true,
  });
  await expect(
    result.getByRole("region", { name: "기존 시간과 비교" }),
  ).toContainText("선택한 할 일의 시간을 저장하면 아래 시간이 바뀌어요.");
  await expect(
    result.getByRole("region", { name: "기존 시간과 비교" }),
  ).toContainText("2026. 11. 17.");
  expect(approvals).toBe(0);
  expect(legacyWrites).toBe(0);
  await result.screenshot({
    path: test.info().outputPath("replacement-comparison.png"),
  });
  await result
    .getByRole("button", { name: "선택한 시간으로 변경", exact: true })
    .evaluate((button: HTMLButtonElement) => {
      button.click();
      button.click();
    });
  await expect(result).toContainText("캘린더 저장 완료");
  await expect(result).toContainText("변경 전 시간 기록");
  expect(previews).toBe(1);
  expect(approvals).toBe(1);
  expect(legacyWrites).toBe(0);
  await result
    .getByRole("button", { name: "시간 다시 정하기", exact: true })
    .click();
  await expect(result).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /선택한 할 일/ })).toHaveCount(
    0,
  );
  await expect(
    page.getByRole("button", { name: "저장한 시간 다시 정하기", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("stale replacement never deletes directly and changing mode drops old preview and selection", async ({
  page,
}) => {
  await open(page, true);
  let approvals = 0;
  await page.route("**/test-api/api/scheduling/preview", (r) =>
    r.fulfill({ status: 201, json: plan() }),
  );
  await page.route(
    "**/test-api/api/scheduling/plans/replace-plan/approve",
    (r) => {
      approvals++;
      return r.fulfill({
        status: 409,
        json: { detail: "기존 시간 등록가 변경됐어요. 다시 확인해 주세요." },
      });
    },
  );
  await page
    .getByRole("button", { name: "새 시간 추천 보기", exact: true })
    .click();
  const result = page.getByRole("region", {
    name: "추천 시간 미리보기",
    exact: true,
  });
  await result
    .getByRole("checkbox", {
      name: "다시 시간 등록할 보고서 추천 시간 포함",
      exact: true,
    })
    .uncheck();
  await expect(
    result.getByRole("region", { name: "기존 시간과 비교" }),
  ).toContainText("기존 시간 유지");
  await expect(
    result.getByRole("button", { name: "선택한 시간으로 변경", exact: true }),
  ).toBeDisabled();
  await result
    .getByRole("checkbox", {
      name: "다시 시간 등록할 보고서 추천 시간 포함",
      exact: true,
    })
    .check();
  await result
    .getByRole("button", { name: "선택한 시간으로 변경", exact: true })
    .click();
  await expect(result.getByRole("alert")).toContainText(
    "기존 시간 등록가 변경됐어요",
  );
  expect(approvals).toBe(1);
  await page
    .getByRole("button", { name: "시간 미정 할 일", exact: true })
    .click();
  await expect(result).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /선택한 할 일/ })).toHaveCount(
    0,
  );
  await expect(
    page.getByRole("button", { name: "추천 시간 보기", exact: true }),
  ).toBeDisabled();
});

test("saved direct-time tasks are listed before search and blocked items explain their limits", async ({
  page,
}) => {
  await mockApi(page);
  await login(page);
  const fixed = {
    ...task,
    id: "fixed-task",
    title: "직접 정한 회의",
    schedule_type: "fixed",
    estimated_minutes: null,
    planning_minutes: 120,
    earliest_start: "2026-11-18T00:00:00Z",
    latest_end: "2026-11-18T02:00:00Z",
    replan_disabled_reason: null,
  };
  const started = {
    ...fixed,
    id: "started-task",
    title: "이미 시작한 회의",
    replan_disabled_reason: "이미 시작한 일정이에요.",
  };
  await page.route("**/test-api/api/scheduling/tasks?*", (r) => {
    const params = new URL(r.request().url()).searchParams;
    const q = params.get("q") ?? "";
    return r.fulfill({
      json: {
        entries:
          params.get("replace_existing") === "true"
            ? [fixed, started].filter((t) => t.title.includes(q))
            : [],
        has_more: false,
      },
    });
  });
  await page.goto("/planning?mode=replan");
  const panel = page.getByRole("region", { name: "시간을 정할 할 일 목록" });
  await expect(
    panel.getByRole("checkbox", { name: /직접 정한 회의/ }),
  ).toBeEnabled();
  await expect(
    panel.getByRole("checkbox", { name: /이미 시작한 회의/ }),
  ).toBeDisabled();
  await expect(panel).toContainText("이미 시작한 일정이에요.");
  await expect(panel).toContainText("120분");
  await page.evaluate(() => (document.documentElement.dataset.theme = "dark"));
  await panel.screenshot({
    path: test.info().outputPath("fixed-replanning-picker.png"),
  });
  const search = page.getByRole("searchbox", { name: "할 일 제목 검색" });
  await search.fill("직접 정한");
  await expect(panel.getByRole("checkbox")).toHaveCount(1);
  await search.fill("");
  await expect(panel.getByRole("checkbox")).toHaveCount(2);
  await panel.getByRole("checkbox", { name: /직접 정한 회의/ }).check();
  const current = plan();
  current.blocks = [
    {
      ...current.blocks[0],
      task_id: fixed.id,
      title: fixed.title,
      end_at: "2026-11-16T02:00:00Z",
    },
  ];
  current.details.tasks = [
    {
      ...current.details.tasks[0],
      id: fixed.id,
      title: fixed.title,
      minutes: 120,
    },
  ];
  current.details.replaced_blocks = [
    {
      ...current.details.replaced_blocks[0],
      task_id: fixed.id,
      title: fixed.title,
    },
  ];
  let writes = 0;
  await page.route("**/test-api/api/scheduling/preview", (r) => {
    expect(r.request().postDataJSON()).toMatchObject({
      task_ids: [fixed.id],
      replace_existing: true,
    });
    return r.fulfill({ status: 201, json: current });
  });
  await page.route(
    "**/test-api/api/scheduling/plans/replace-plan/approve",
    (r) => {
      writes++;
      expect(r.request().postDataJSON().blocks).toHaveLength(1);
      current.approved_at = "2026-11-10T03:00:00Z";
      current.approved_event_ids = ["new-block"];
      return r.fulfill({ json: current });
    },
  );
  await page.getByText("추천 조건", { exact: true }).click();
  await page.getByLabel("추천 기간 시작일", { exact: true }).fill("2026-11-16");
  await page.getByLabel("추천 기간 종료일", { exact: true }).fill("2026-11-16");
  await page
    .getByRole("button", { name: "새 시간 추천 보기", exact: true })
    .click();
  const result = page.getByRole("region", {
    name: "추천 시간 미리보기",
    exact: true,
  });
  await expect(result).toContainText(fixed.title);
  expect(writes).toBe(0);
  await result
    .getByRole("button", { name: "선택한 시간으로 변경", exact: true })
    .click();
  await expect(result).toContainText("캘린더 저장 완료");
  expect(writes).toBe(1);
});
