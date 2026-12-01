"use client";
import { CategoryFilter, type Category } from "@/components/category-badge";
import { useCallback, useId, useState } from "react";
import { Empty, ErrorNotice, Loading } from "@/components/feedback";
import { PageHeading } from "@/components/page-heading";
import { Pagination } from "@/components/pagination";
import { useResource } from "@/lib/api/use-resource";
import type { ScheduleType, TaskSort } from "@/types/task";
import { tasksApi } from "./api";
import { TaskRows } from "./task-rows";
import { NewRegistrationLink } from "@/features/deadlines/new-registration-link";

export function TaskList() {
  const completedLabelId = useId();
  const typeLabelId = useId();
  const sortLabelId = useId();
  const [filters, setFilters] = useState({
    completed: "all",
    type: "all",
    sort: "default" as TaskSort,
    category: null as Category | null,
    page: 0,
  });
  return (
    <>
      <PageHeading
        eyebrow="YOUR TASKS"
        title="작업"
        description="해야 할 일을 정리하고 하나씩 완료해 보세요."
        action={
          <NewRegistrationLink className="button" mode="manual">
            ＋ 수동 일정 등록
          </NewRegistrationLink>
        }
      />
      <CategoryFilter
        value={filters.category}
        onChange={(category) => setFilters({ ...filters, category, page: 0 })}
      />
      <div className="task-filters">
        <label>
          <span id={completedLabelId}>완료 상태</span>
          <select
            aria-labelledby={completedLabelId}
            value={filters.completed}
            onChange={(event) =>
              setFilters({ ...filters, completed: event.target.value, page: 0 })
            }
          >
            <option value="all">전체</option>
            <option value="false">미완료</option>
            <option value="true">완료</option>
          </select>
        </label>
        <label>
          <span id={typeLabelId}>작업 유형</span>
          <select
            aria-labelledby={typeLabelId}
            value={filters.type}
            onChange={(event) =>
              setFilters({ ...filters, type: event.target.value, page: 0 })
            }
          >
            <option value="all">전체</option>
            <option value="flexible">시간 미정 할 일</option>
            <option value="fixed">시간이 정해진 일정</option>
          </select>
        </label>
        <label>
          <span id={sortLabelId}>정렬 기준</span>
          <select
            aria-labelledby={sortLabelId}
            value={filters.sort}
            onChange={(event) =>
              setFilters({
                ...filters,
                sort: event.target.value as TaskSort,
                page: 0,
              })
            }
          >
            <option value="default">최근 등록 순</option>
            <option value="priority">우선순위 높은 순</option>
          </select>
        </label>
      </div>
      <TaskPage
        key={`${filters.completed}-${filters.type}-${filters.sort}-${filters.page}`}
        category={filters.category}
        completed={filters.completed}
        type={filters.type}
        sort={filters.sort}
        page={filters.page}
        onPage={(page) => setFilters({ ...filters, page })}
      />
    </>
  );
}
function TaskPage({
  category,
  completed,
  type,
  sort,
  page,
  onPage,
}: {
  category: Category | null;
  completed: string;
  type: string;
  sort: TaskSort;
  page: number;
  onPage: (page: number) => void;
}) {
  const loader = useCallback(
    () =>
      tasksApi.list({
        category,
        offset: page * 50,
        is_completed: completed === "all" ? undefined : completed === "true",
        schedule_type: type === "all" ? undefined : (type as ScheduleType),
        sort,
      }),
    [completed, type, sort, page, category],
  );
  const { data, error, loading, reload } = useResource(loader);
  if (loading) return <Loading />;
  if (error) return <ErrorNotice message={error} retry={reload} />;
  return (
    <>
      <section className="card">
        <div className="section-header">
          <h2>작업 목록</h2>
          <span className="small muted">
            {sort === "priority" ? "우선순위 높은 순" : "최근 등록 순"}
          </span>
        </div>
        {data?.length ? (
          <TaskRows tasks={data} onUpdated={reload} />
        ) : (
          <Empty title="표시할 작업이 없어요">
            새 작업을 등록하거나 필터를 변경해 보세요.
          </Empty>
        )}
      </section>
      <Pagination page={page} count={data?.length ?? 0} onChange={onPage} />
    </>
  );
}
