'use client';

import { Area, AreaChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart';
import { formatCompactCurrency, formatCurrency, formatShortDateKey } from '@/lib/format';
import { groupBy } from '@/services/http-analytics';
import type { TrendPoint } from '@/types';

const chartConfig = {
  tollExpense: { label: 'Toll expense', color: 'var(--chart-1)' },
} satisfies ChartConfig;

export function TollTrendChart({ points }: { points: TrendPoint[] }) {
  const series = [...groupBy(points, (point) => point.currency ?? 'USD')];
  if (!series.length) return <p className="text-sm text-muted-foreground">No toll trend in this period.</p>;
  return <div className="space-y-4">
    {series.map(([currency, rows]) => (
      <div key={currency}>
        {series.length > 1 && <p className="text-sm font-medium">{currency}</p>}
        <CurrencyTrend points={rows} currency={currency} />
      </div>
    ))}
  </div>;
}

function CurrencyTrend({ points, currency }: { points: TrendPoint[]; currency: string }) {
  return (
    <ChartContainer config={chartConfig} className="h-72 w-full">
      <AreaChart data={points} margin={{ left: 4, right: 8, top: 8 }}>
        <CartesianGrid vertical={false} />
        <XAxis
          dataKey="bucket"
          tickLine={false}
          axisLine={false}
          tickMargin={8}
          minTickGap={24}
          tickFormatter={(value: string) => formatShortDateKey(value)}
        />
        <YAxis
          tickLine={false}
          axisLine={false}
          width={64}
          tickFormatter={(value: number) => formatCompactCurrency(value, currency)}
        />
        <ChartTooltip
          content={
            <ChartTooltipContent
              labelFormatter={(value) => formatShortDateKey(String(value))}
              formatter={(value) => formatCurrency(Number(value), currency)}
            />
          }
        />
        <Area
          dataKey="tollExpense"
          type="monotone"
          stroke="var(--color-tollExpense)"
          fill="var(--color-tollExpense)"
          fillOpacity={0.18}
          strokeWidth={2}
        />
      </AreaChart>
    </ChartContainer>
  );
}
