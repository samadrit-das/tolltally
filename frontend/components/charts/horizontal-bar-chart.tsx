'use client';

import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart';
import type { BarDatum } from './count-bar-chart';

interface HorizontalBarChartProps {
  data: BarDatum[];
  seriesName: string;
  formatValue: (value: number) => string;
  labelWidth?: number;
}

export function HorizontalBarChart({ data, seriesName, formatValue, labelWidth = 150 }: HorizontalBarChartProps) {
  const config = { value: { label: seriesName, color: 'var(--chart-1)' } } satisfies ChartConfig;

  return (
    <ChartContainer config={config} className="w-full" style={{ height: Math.max(160, data.length * 40 + 24) }}>
      <BarChart data={data} layout="vertical" margin={{ left: 4, right: 16, top: 4, bottom: 4 }}>
        <CartesianGrid horizontal={false} />
        <XAxis type="number" hide />
        <YAxis
          type="category"
          dataKey="label"
          width={labelWidth}
          tickLine={false}
          axisLine={false}
          tick={{ fontSize: 12 }}
        />
        <ChartTooltip
          cursor={false}
          content={<ChartTooltipContent hideLabel formatter={(value) => formatValue(Number(value))} />}
        />
        <Bar dataKey="value" fill="var(--color-value)" radius={[0, 6, 6, 0]} barSize={18} />
      </BarChart>
    </ChartContainer>
  );
}
