type ProgressBarProps = {
  value?: number | null;
  label: string;
  testId?: string;
};

/**
 * A determinate bar only when the backend supplies a real percentage.
 * Otherwise it is explicitly indeterminate; no timer-based fake progress.
 */
export function ProgressBar({ value, label, testId }: ProgressBarProps) {
  const numericValue = typeof value === 'number' && Number.isFinite(value)
    ? Math.max(0, Math.min(100, value))
    : null;
  const determinate = numericValue !== null;
  const roundedValue = determinate ? Math.round(numericValue) : null;

  return (
    <div className="mt-4" data-testid={testId}>
      <div className="mb-2 flex items-start justify-between gap-3 text-xs">
        <span className="leading-5 text-[#c5cbd0]">{label}</span>
        {roundedValue !== null && (
          <span className="shrink-0 font-semibold tabular-nums text-white">{roundedValue}%</span>
        )}
      </div>
      <div
        role="progressbar"
        aria-label="Generation progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuetext={label}
        {...(roundedValue !== null ? { 'aria-valuenow': roundedValue } : {})}
        className="h-2 overflow-hidden rounded-full border border-line bg-[#252b1d]"
      >
        <div
          className={determinate
            ? 'h-full rounded-full bg-accent transition-[width] duration-300'
            : 'h-full w-1/3 animate-pulse rounded-full bg-accent'}
          style={determinate ? { width: `${numericValue}%` } : undefined}
        />
      </div>
      {!determinate && (
        <p className="mt-2 text-[10px] leading-4 text-muted">
          Percentage unavailable; showing the current backend stage.
        </p>
      )}
    </div>
  );
}
