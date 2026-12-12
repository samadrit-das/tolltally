'use client';

import { Cell, Pie, PieChart } from 'recharts';
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart';
import { formatCurrency } from '@/lib/format';
import type { ExpenseSlice } from '@/types';

const SLICE_COLORS = ['var(--chart-1)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-4)', 'var(--chart-5)'];

export function ExpenseDonut({ slices }: { slices: ExpenseSlice[] }) {
  const config = Object.fromEntries(
    slices.map((slice, index) => [slice.label, { label: slice.label, color: SLICE_COLORS[index % SLICE_COLORS.length] }]),
  ) satisfies ChartConfig;

  return (
    <ChartContainer config={config} className="mx-auto h-64 w-full">
      <PieChart>
        <ChartTooltip
          content={
            <ChartTooltipContent
              nameKey="label"
              hideLabel
              formatter={(value) => formatCurrency(Number(value), slices[0]?.currency)}
            />
          }
        />
        <Pie
          data={slices}
          dataKey="tollExpense"
          nameKey="label"
          innerRadius={58}
          outerRadius={92}
          paddingAngle={2}
          strokeWidth={0}
        >
          {slices.map((slice, index) => (
            <Cell key={slice.label} fill={SLICE_COLORS[index % SLICE_COLORS.length]} />
          ))}
        </Pie>
      </PieChart>
    </ChartContainer>
  );
}
