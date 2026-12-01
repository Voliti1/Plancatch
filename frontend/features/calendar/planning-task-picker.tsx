"use client";
import { useScheduleTime } from "@/features/settings/time-zone";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Empty, ErrorNotice, Loading } from "@/components/feedback";
import { PriorityBadge } from "@/components/priority-badge";
import { api, errorMessage } from "@/lib/api/client";
import { useResource } from "@/lib/api/use-resource";
import { toSeoulInput } from "@/lib/date/seoul";
import type { Task } from "@/types/task";
import { dayLabel } from "./dates";

export type PlanningTask = Task & {
  sort_at?: string | null;
  completion_due_at?: string | null;
  planning_minutes?: number | null;
  replan_disabled_reason?: string | null;
};
type Page = {
  entries: PlanningTask[];
  has_more: boolean;
  next_offset?: number | null;
};
const korean = new Intl.Collator("ko-KR");
function sortTime(task: PlanningTask) {
  const time = Date.parse(
    task.sort_at ?? task.latest_end ?? task.earliest_start ?? "",
  );
  return Number.isFinite(time) ? time : Infinity;
}

export const newPlanningTask = "/sources/new?mode=manual&timing=flexible";

export function loadPlanningTasks(
  replaceExisting: boolean,
  signal: AbortSignal,
  query = "",
  offset = 0,
  ids: string[] = [],
) {
  const params = new URLSearchParams({ q: query });
  if (offset) params.set("offset", String(offset));
  if (replaceExisting) params.set("replace_existing", "true");
  ids.forEach((id) => params.append("ids", id));
  return api<Page>("/api/scheduling/tasks?" + params, { signal });
}

export const taskMinutes = (task: PlanningTask) =>
  task.planning_minutes ?? task.estimated_minutes;
export const selectableTask = (task: PlanningTask) =>
  Boolean(taskMinutes(task)) && !task.replan_disabled_reason;

function TaskTiming({ task }: { task: PlanningTask }) {
  const { formatLocal } = useScheduleTime();
  const due = task.completion_due_at ?? task.latest_end;
  return (
    <small>
      {taskMinutes(task) ? taskMinutes(task) + "분" : "소요시간 미정"}
      {" · "}
      {task.schedule_type === "fixed" && task.earliest_start && task.latest_end
        ? "현재 시간 " +
          formatLocal(task.earliest_start) +
          " → " +
          formatLocal(task.latest_end)
        : due
          ? "완료 기한 " + formatLocal(due)
          : "마감일 없음"}
    </small>
  );
}

export function PlanningTaskPicker({
  selected,
  onChange,
  replaceExisting,
}: {
  selected: PlanningTask[];
  onChange: (tasks: PlanningTask[]) => void;
  replaceExisting: boolean;
}) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [lastData, setLastData] = useState<Page | null>(null);
  const [extra, setExtra] = useState<{
    base: Page;
    entries: PlanningTask[];
    has_more: boolean;
    offset: number;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const more = useRef<AbortController | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => () => more.current?.abort(), []);
  const tasks = useResource(
    useCallback(
      (signal: AbortSignal) =>
        loadPlanningTasks(replaceExisting, signal, query).then((data) => {
          setLastData(data);
          return data;
        }),
      [query, replaceExisting],
    ),
  );
  const activeData = tasks.data ?? lastData;
  const current = extra?.base === activeData ? extra : null;
  const rows = new Map(
    [...(activeData?.entries ?? []), ...(current?.entries ?? [])].map(
      (task) => [task.id, task],
    ),
  );
  const groups = new Map<string, PlanningTask[]>();
  const sorted = [...rows.values()].sort(
    (a, b) =>
      sortTime(a) - sortTime(b) ||
      b.priority - a.priority ||
      korean.compare(a.title, b.title) ||
      a.id.localeCompare(b.id),
  );
  sorted.forEach((task) => {
    const value = task.sort_at ?? task.latest_end ?? task.earliest_start;
    const day =
      value && Number.isFinite(Date.parse(value))
        ? toSeoulInput(value).slice(0, 10)
        : "";
    const group = groups.get(day);
    if (group) group.push(task);
    else groups.set(day, [task]);
  });
  const initialLoading = tasks.loading && !lastData;
  const searching =
    !initialLoading &&
    !tasks.error &&
    (tasks.loading || search.trim() !== query);
  const hasMore = current?.has_more ?? activeData?.has_more;

  async function nextPage() {
    const base = activeData;
    if (!base || more.current) return;
    const controller = new AbortController();
    const offset = current?.offset ?? base.next_offset ?? 100;
    more.current = controller;
    setBusy(true);
    setError("");
    try {
      const next = await loadPlanningTasks(
        replaceExisting,
        controller.signal,
        query,
        offset,
      );
      if (!controller.signal.aborted) {
        setExtra({
          base,
          entries: [...(current?.entries ?? []), ...next.entries],
          has_more: next.has_more,
          offset: next.next_offset ?? offset + 100,
        });
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(errorMessage(err));
    } finally {
      if (more.current === controller) {
        more.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <div className="planning-picker">
      <label>
        할 일 제목 검색
        <input
          type="search"
          autoComplete="off"
          placeholder="할 일 또는 마감일 제목을 입력하세요"
          value={search}
          maxLength={255}
          onChange={(event) => {
            more.current?.abort();
            more.current = null;
            setBusy(false);
            setError("");
            setSearch(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              more.current?.abort();
              more.current = null;
              setBusy(false);
              setError("");
              setQuery(search.trim());
            }
          }}
        />
      </label>
      <section
        className="planning-picker-list"
        aria-label="시간을 정할 할 일 목록"
      >
        {initialLoading ? (
          <Loading />
        ) : tasks.error ? (
          <ErrorNotice message={tasks.error} retry={tasks.reload} />
        ) : rows.size ? (
          <>
            {searching && (
              <p className="small muted planning-search-status" role="status">
                검색 중…
              </p>
            )}
            {[...groups].map(([day, items]) => (
              <div key={day} className="planning-picker-group">
                <h3>{day ? dayLabel(day) : "날짜 미정"}</h3>
                <ul className="planning-tasks">
                  {items.map((task) => {
                    const checked = selected.some(
                      (item) => item.id === task.id,
                    );
                    return (
                      <li key={task.id} data-selected={checked || undefined}>
                        <label className="checkbox-row">
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={
                              !checked &&
                              (selected.length >= 20 || !selectableTask(task))
                            }
                            onChange={(event) =>
                              onChange(
                                event.target.checked
                                  ? [...selected, task]
                                  : selected.filter(
                                      (item) => item.id !== task.id,
                                    ),
                              )
                            }
                          />
                          <span>
                            <span className="planning-task-title-row">
                              <strong>{task.title}</strong>
                              <PriorityBadge value={task.priority} />
                            </span>
                            <TaskTiming task={task} />
                            {replaceExisting &&
                              task.schedule_type === "fixed" &&
                              task.earliest_start && (
                                <small>
                                  직접 지정한 일정 · 나누지 않고 이동
                                </small>
                              )}
                            {task.replan_disabled_reason && (
                              <small>{task.replan_disabled_reason}</small>
                            )}
                          </span>
                        </label>
                        {!selectableTask(task) && (
                          <Link href={"/tasks/" + encodeURIComponent(task.id)}>
                            {task.replan_disabled_reason
                              ? "일정 상세 보기"
                              : "소요시간 설정"}
                          </Link>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
            {error && <ErrorNotice message={error} />}
            {hasMore && (
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={nextPage}
              >
                {busy ? "불러오는 중…" : "할 일 더 보기"}
              </button>
            )}
          </>
        ) : (
          <Empty
            title={
              query
                ? "검색 결과가 없어요"
                : replaceExisting
                  ? "시간을 다시 정할 할 일이 없어요"
                  : "아직 시간을 정할 할 일이 없어요"
            }
          >
            {query ? (
              replaceExisting ? (
                "저장한 시간이 있는 할 일이나 마감일의 제목을 확인해 주세요."
              ) : (
                "시간 미정 할 일(flexible)만 검색되며, 이미 배치된 할 일은 '저장한 시간 다시 정하기' 탭에서 찾을 수 있어요."
              )
            ) : replaceExisting ? (
              "시간이 저장된 할 일이 없어요. 직접 시간을 정한 할 일과 추천으로 저장한 할 일이 이 목록에 표시돼요."
            ) : (
              <span className="planning-picker-empty-action">
                <span>
                  추천받을 할 일이 없나요? 시간이 정해지지 않은 할 일로 등록하고
                  예상 소요시간을 입력해 주세요.
                </span>
                <Link href={newPlanningTask} className="button secondary">
                  새 할 일 만들기
                </Link>
              </span>
            )}
          </Empty>
        )}
      </section>
      {!replaceExisting && (rows.size > 0 || Boolean(query)) && (
        <p className="small">
          <Link href={newPlanningTask}>새 할 일 만들기</Link>
        </p>
      )}
      {selected.length > 0 && (
        <div className="planning-selected">
          <div className="section-header">
            <h3>선택한 할 일 {selected.length}개</h3>
            <button
              type="button"
              className="text-button"
              onClick={() => onChange([])}
            >
              모두 해제
            </button>
          </div>
          <ul className="planning-selected-list">
            {selected.map((task) => (
              <li key={task.id}>
                <span>
                  <strong>{task.title}</strong>
                  <TaskTiming task={task} />
                </span>
                <button
                  type="button"
                  className="text-button"
                  aria-label={task.title + " 선택 해제"}
                  onClick={() =>
                    onChange(selected.filter((item) => item.id !== task.id))
                  }
                >
                  해제
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
