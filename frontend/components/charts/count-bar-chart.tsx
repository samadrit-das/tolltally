'use client';

import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart';

export interface BarDatum {
  label: string;
  value: number;
}

interface CountBarChartProps {
  data: BarDatum[];
  seriesName: string;
  formatValue?: (value: number) => string;
  formatLabel?: (label: string) => string;
  height?: number;
}

export function CountBarChart({
  data,
  seriesName,
  formatValue = (value) => value.toLocaleString('en-US'),
  formatLabel = (label) => label,
  height = 260,
}: CountBarChartProps) {
  const config = { value: { label: seriesName, color: 'var(--chart-1)' } } satisfies ChartConfig;

  return (
    <ChartContainer config={config} className="w-full" style={{ height }}>
      <BarChart data={data} margin={{ left: 4, right: 8, top: 8 }}>
        <CartesianGrid vertical={false} />
        <XAxis
          dataKey="label"
          tickLine={false}
          axisLine={false}
          tickMargin={8}
          minTickGap={16}
          tickFormatter={(value: string) => formatLabel(value)}
        />
        <YAxis tickLine={false} axisLine={false} width={56} tickFormatter={(value: number) => formatValue(value)} />
        <ChartTooltip
          cursor={false}
          content={<ChartTooltipContent labelFormatter={(value) => formatLabel(String(value))} formatter={(value) => formatValue(Number(value))} />}
        />
        <Bar dataKey="value" fill="var(--color-value)" radius={[6, 6, 0, 0]} />
      </BarChart>
    </ChartContainer>
  );
}
