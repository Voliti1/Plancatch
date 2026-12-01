"use client";

export const PRIORITY_LABELS: Record<number, string> = {
  1: "매우 낮음",
  2: "낮음",
  3: "보통",
  4: "높음",
  5: "매우 높음",
};

export function priorityLabel(value: number): string {
  return PRIORITY_LABELS[value] ?? "보통";
}

export function PriorityBadge({
  value,
  className,
}: {
  value: number;
  className?: string;
}) {
  const level = value >= 1 && value <= 5 ? Math.trunc(value) : 3;
  const classes = ["priority-badge", `priority-${level}`, className]
    .filter(Boolean)
    .join(" ");
  return (
    <span className={classes} data-priority={level}>
      {priorityLabel(level)}
    </span>
  );
}
