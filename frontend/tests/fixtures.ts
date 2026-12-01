// Test-only API responses. Production features never import these fixtures.
import { expect, type Page } from "@playwright/test";
import type { Deadline, Source } from "../types/api";
import type { Task } from "../types/task";
export const user = {
  id: "test-user",
  email: "tester@example.com",
  display_name: "테스터",
  is_active: true,
  created_at: "2026-09-16T00:00:00Z",
};
// Synthetic API calculation only; production displays the server's safe_due_at.
function withSafetyDate(deadline: Deadline): Deadline {
  const buffer = deadline.safety_buffer_minutes;
  return {
    ...deadline,
    safe_due_at:
      buffer == null
        ? null
        : new Date(Date.parse(deadline.due_at) - buffer * 60000).toISOString(),
  };
}
export async function mockApi(
  page: Page,
  initialSources: Source[] = [],
  initial: { deadlines?: Deadline[]; tasks?: Task[]; token?: string } = {},
) {
  let profile = { ...user };
  const sources: Source[] = initialSources.map((source) => ({ ...source }));
  const deadlines: Deadline[] = (initial.deadlines ?? []).map((item) => ({
    ...item,
  }));
  const tasks: Task[] = (initial.tasks ?? []).map((item) => ({ ...item }));
  let nextTaskId = 1;
  await page.route("**/test-api/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/test-api", "");
    const method = request.method();
    if (path === "/api/schedules/conflicts" && method === "POST")
      return route.fulfill({
        json: {
          conflicts: [],
          truncated: false,
          coverage_limited: false,
          is_recurring: false,
          scope: "local",
          checked_from: "2026-11-10T00:00:00Z",
          checked_until: "2026-11-11T00:00:00Z",
        },
      });
    if (path === "/api/integrations/google-calendar/status" && method === "GET")
      return route.fulfill({
        json: {
          configured: true,
          connected: false,
          reconnect_required: false,
          pending: false,
          connected_at: null,
          refresh_expires_at: null,
        },
      });
    if (
      path === "/api/integrations/google-calendar/auto-sync/deletions" &&
      method === "GET"
    )
      return route.fulfill({ json: { entries: [], has_more: false } });
    if (
      path === "/api/integrations/google-calendar/auto-sync" &&
      method === "GET"
    )
      return route.fulfill({
        json: {
          state: "not_connected",
          note: "구글 계정을 연결하면 이후 변경이 자동 반영돼요.",
          retryable: false,
        },
      });
    if (path === "/api/auth/google/challenge")
      return route.fulfill({ json: { client_id: null, nonce: null } });
    if (path === "/api/auth/signup") {
      const body = request.postDataJSON();
      expect(body.password.length).toBeGreaterThanOrEqual(8);
      return route.fulfill({ status: 201, json: user });
    }
    if (path === "/api/auth/login")
      return route.fulfill({
        json: {
          access_token: initial.token ?? "test-only-placeholder",
          token_type: "bearer",
          expires_in: 3600,
        },
      });
    if (path === "/api/kakao/login/status")
      return route.fulfill({ json: { configured: false } });
    expect(request.headers().authorization).toBe(
      `Bearer ${initial.token ?? "test-only-placeholder"}`,
    );
    if (path === "/api/auth/me") {
      if (method === "PATCH")
        profile = { ...profile, ...request.postDataJSON() };
      return route.fulfill({ json: profile });
    }
    if (path === "/api/scheduled-events" && method === "GET")
      return route.fulfill({ json: [] });
    if (path === "/api/calendar/registrations" && method === "GET") {
      const first = Date.parse(url.searchParams.get("start_from")!),
        last = Date.parse(url.searchParams.get("end_before")!);
      const entries = [
        ...deadlines
          .filter(
            (d) => Date.parse(d.due_at) >= first && Date.parse(d.due_at) < last,
          )
          .map((d) => ({
            id: d.id,
            kind: "deadline",
            title: d.title,
            start_at: d.due_at,
            category: d.category,
            end_at: null,
            is_confirmed: d.is_confirmed,
            is_completed: false,
          })),
        ...tasks
          .filter(
            (t) =>
              t.schedule_type === "fixed" &&
              t.earliest_start &&
              t.latest_end &&
              Date.parse(t.earliest_start) < last &&
              Date.parse(t.latest_end) > first,
          )
          .map((t) => ({
            id: t.id,
            kind: "fixed_task",
            title: t.title,
            start_at: t.earliest_start,
            category: t.category,
            end_at: t.latest_end,
            is_confirmed: true,
            is_completed: t.is_completed,
          })),
      ];
      return route.fulfill({ json: { entries, has_more: false } });
    }
    if (path === "/api/sources") {
      if (method === "POST") {
        const source = {
          id: `source-${sources.length + 1}`,
          original_url: null,
          original_text: null,
          title: null,
          extracted_text: null,
          storage_key: null,
          processing_status: "pending",
          error_message: null,
          created_at: "2026-09-16T00:00:00Z",
          updated_at: "2026-09-16T00:00:00Z",
          ...request.postDataJSON(),
        };
        sources.push(source);
        return route.fulfill({ status: 201, json: source });
      }
      return route.fulfill({ json: sources });
    }
    if (path.startsWith("/api/sources/")) {
      if (path.endsWith("/ai-analyses") && method === "GET")
        return route.fulfill({ json: [] });
      const id = decodeURIComponent(path.slice("/api/sources/".length));
      const index = sources.findIndex((source) => source.id === id);
      if (index === -1)
        return route.fulfill({
          status: 404,
          json: { detail: "Source not found" },
        });
      if (method === "DELETE") {
        sources.splice(index, 1);
        return route.fulfill({ status: 204 });
      }
      if (method === "PATCH") {
        sources[index] = {
          ...sources[index],
          ...request.postDataJSON(),
          updated_at: "2026-09-30T01:00:00Z",
        };
      }
      return route.fulfill({ json: sources[index] });
    }
    if (path === "/api/deadlines") {
      if (method === "POST") {
        expect(request.postDataJSON()).not.toHaveProperty("safe_due_at");
        const deadline = withSafetyDate({
          id: "deadline-1",
          safety_buffer_minutes: null,
          safe_due_at: null,
          confidence: null,
          evidence_text: null,
          created_at: "2026-09-16T00:00:00Z",
          updated_at: "2026-09-16T00:00:00Z",
          ...request.postDataJSON(),
        });
        deadlines.push(deadline);
        return route.fulfill({ status: 201, json: deadline });
      }
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 50);
      return route.fulfill({
        json: deadlines
          .filter(
            (item) =>
              !url.searchParams.get("category") ||
              item.category === url.searchParams.get("category"),
          )
          .slice(offset, offset + limit),
      });
    }
    if (path.startsWith("/api/deadlines/")) {
      const index = deadlines.findIndex(
        (item) => item.id === path.slice("/api/deadlines/".length),
      );
      if (index === -1)
        return route.fulfill({
          status: 404,
          json: { detail: "Deadline not found" },
        });
      if (method === "DELETE") {
        deadlines.splice(index, 1);
        return route.fulfill({ status: 204 });
      }
      if (method === "PATCH") {
        expect(request.postDataJSON()).not.toHaveProperty("safe_due_at");
        deadlines[index] = withSafetyDate({
          ...deadlines[index],
          ...request.postDataJSON(),
        });
      }
      return route.fulfill({ json: deadlines[index] });
    }
    if (path === "/api/schedules" && method === "GET") {
      const q = (url.searchParams.get("q") ?? "").trim().toLowerCase();
      const offset = Number(url.searchParams.get("offset") ?? 0),
        limit = Number(url.searchParams.get("limit") ?? 50);
      const entries = [
        ...(url.searchParams.get("include_deadlines") !== "false"
          ? deadlines.map((item) => ({
              kind: "deadline" as const,
              item: withSafetyDate(item),
              at: Date.parse(item.due_at),
            }))
          : []),
        ...(url.searchParams.get("include_tasks") !== "false"
          ? tasks.map((item) => ({
              kind: "task" as const,
              item,
              at:
                item.earliest_start || item.latest_end
                  ? Date.parse((item.earliest_start ?? item.latest_end)!)
                  : Infinity,
            }))
          : []),
      ]
        .filter(
          (entry) =>
            entry.item.title.toLowerCase().includes(q) &&
            (!url.searchParams.get("category") ||
              entry.item.category === url.searchParams.get("category")),
        )
        .sort(
          (a, b) =>
            a.at - b.at ||
            a.kind.localeCompare(b.kind) ||
            a.item.id.localeCompare(b.item.id),
        );
      return route.fulfill({
        json: {
          entries: entries
            .slice(offset, offset + limit)
            .map(({ kind, item }) => ({ kind, item })),
          has_more: entries.length > offset + limit,
        },
      });
    }
    if (path === "/api/tasks") {
      if (method === "POST") {
        const body = request.postDataJSON();
        const allowed = [
          "recurrence",
          "google_reminders",
          "deadline_id",
          "title",
          "category",
          "description",
          "estimated_minutes",
          "priority",
          "schedule_type",
          "earliest_start",
          "latest_end",
          "is_completed",
        ];
        expect(
          Object.keys(body).every((key) => allowed.includes(key)),
        ).toBeTruthy();
        const task = {
          id: `task-${nextTaskId++}`,
          completed_at: body.is_completed ? "2026-09-30T01:00:00Z" : null,
          created_at: "2026-09-30T00:00:00Z",
          updated_at: "2026-09-30T00:00:00Z",
          ...body,
        };
        tasks.unshift(task);
        return route.fulfill({ status: 201, json: task });
      }
      const deadline = url.searchParams.get("deadline_id");
      const completed = url.searchParams.get("is_completed");
      const scheduleType = url.searchParams.get("schedule_type");
      const filtered = tasks.filter(
        (task) =>
          (!deadline || task.deadline_id === deadline) &&
          (!url.searchParams.get("category") ||
            task.category === url.searchParams.get("category")) &&
          (completed === null ||
            task.is_completed === (completed === "true")) &&
          (!scheduleType || task.schedule_type === scheduleType),
      );
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? 50);
      const sort = url.searchParams.get("sort");
      const ordered =
        sort === "priority"
          ? [...filtered].sort(
              (a, b) =>
                Number(a.is_completed) - Number(b.is_completed) ||
                (b.priority ?? 3) - (a.priority ?? 3),
            )
          : filtered;
      return route.fulfill({ json: ordered.slice(offset, offset + limit) });
    }
    if (path.startsWith("/api/tasks/")) {
      const id = path.slice("/api/tasks/".length);
      const index = tasks.findIndex((task) => task.id === id);
      if (index === -1)
        return route.fulfill({
          status: 404,
          json: { detail: "Task not found" },
        });
      if (method === "DELETE") {
        tasks.splice(index, 1);
        return route.fulfill({ status: 204 });
      }
      if (method === "PATCH") {
        const body = request.postDataJSON();
        const task = tasks[index];
        const completed = body.is_completed ?? task.is_completed;
        tasks[index] = {
          ...task,
          ...body,
          updated_at: "2026-09-30T01:00:00Z",
          completed_at: completed
            ? (task.completed_at ?? "2026-09-30T01:00:00Z")
            : null,
        };
      }
      return route.fulfill({ json: tasks[index] });
    }
    return route.fulfill({ status: 404, json: { detail: "Not found" } });
  });
}
export async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("이메일", { exact: true }).fill(user.email);
  await page.getByLabel("비밀번호", { exact: true }).fill("Test-password-123");
  await page.getByRole("button", { name: "로그인 →" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(
    page.getByRole("heading", {
      name: "머릿속 할 일 대신, 눈앞의 계획으로.",
      level: 1,
    }),
  ).toBeVisible();
}
