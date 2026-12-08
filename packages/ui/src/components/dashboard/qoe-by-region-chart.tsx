import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import type { components } from '@/api/types';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { formatCount } from '@/lib/format';

type RegionQoe = components['schemas']['RegionQoe'];

/*
 * Dataviz palette values for chart marks (validated against the white chart
 * surface): the accent is the single-series blue; every bar that is not the
 * story recedes into the de-emphasis gray. Text and axes wear text tokens,
 * never the series color.
 */
const ACCENT_MARK = '#257de0';
const DE_EMPHASIS_MARK = '#c8c8c8';
const GRIDLINE = '#e7e7e7';
const AXIS_BASELINE = '#c2c2c2';
const SECONDARY_INK = '#666666';
const PRIMARY_INK = '#191919';

const BAR_THICKNESS_CAP = 24;

/**
 * Average QoE by region: horizontal bars on one baseline (magnitude
 * comparison across nominal categories — one measure, so no value ramp and no
 * legend), with the worst region carrying the accent and every other bar in
 * the de-emphasis gray. The table below is the chart's data twin: every value
 * is readable without hovering, and the worst region is named in text, never
 * by color alone.
 */
export function QoeByRegionChart({
  regions,
  worstRegion,
}: {
  regions: RegionQoe[] | null;
  worstRegion: string | null;
}) {
  if (!regions || regions.length === 0) {
    return null;
  }
  // The contract returns regions by name ascending; Recharts draws the first
  // category at the bottom, so reverse for a top-down region-01..N reading.
  // Each row also carries a precomputed bar label: the story's value (the
  // worst region) only — every other value lives in the table and tooltip.
  const rows = [...regions].reverse().map((row) => ({
    ...row,
    worstLabel: row.region === worstRegion ? row.avg_qoe.toFixed(1) : '',
  }));
  const rowHeight = 32;
  const chartHeight = rows.length * rowHeight + 24;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Average QoE by region</CardTitle>
        <CardDescription>
          Mean QoE score over each region&apos;s scored customers; the worst region is highlighted.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div
          role="img"
          aria-label="Bar chart of average QoE by region; the table below lists every value"
        >
          <ResponsiveContainer width="100%" height={chartHeight}>
            <BarChart
              data={rows}
              layout="vertical"
              margin={{ top: 0, right: 40, bottom: 0, left: 0 }}
            >
              <CartesianGrid horizontal={false} stroke={GRIDLINE} strokeWidth={1} />
              <XAxis
                type="number"
                domain={[0, 'dataMax']}
                tick={{ fill: SECONDARY_INK, fontSize: 12 }}
                axisLine={{ stroke: AXIS_BASELINE }}
                tickLine={false}
              />
              <YAxis
                type="category"
                dataKey="region"
                width={88}
                tick={{ fill: SECONDARY_INK, fontSize: 12 }}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip
                cursor={{ fill: 'rgba(25, 25, 25, 0.04)' }}
                formatter={(value) => [`${Number(value).toFixed(1)}`, 'Avg QoE']}
              />
              <Bar
                dataKey="avg_qoe"
                maxBarSize={BAR_THICKNESS_CAP}
                radius={[0, 4, 4, 0]}
                isAnimationActive={false}
              >
                {rows.map((row) => (
                  <Cell
                    key={row.region}
                    fill={row.region === worstRegion ? ACCENT_MARK : DE_EMPHASIS_MARK}
                  />
                ))}
                {/* Selective direct label: the story's value only (the worst
                    region); every other value lives in the table and tooltip. */}
                <LabelList
                  dataKey="worstLabel"
                  position="right"
                  style={{ fill: PRIMARY_INK, fontSize: 12, fontWeight: 600 }}
                />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
        <table className="mt-4 w-full text-sm">
          <caption className="sr-only">Average QoE by region, with customers scored</caption>
          <thead>
            <tr className="border-b border-border text-left text-xs text-muted-foreground">
              <th scope="col" className="py-2 pr-4 font-medium">
                Region
              </th>
              <th scope="col" className="py-2 pr-4 text-right font-medium">
                Avg QoE
              </th>
              <th scope="col" className="py-2 text-right font-medium">
                Customers scored
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.region} className="border-b border-border/60 last:border-0">
                <td className="py-2 pr-4">
                  <span className="flex items-center gap-2">
                    {row.region}
                    {row.region === worstRegion && (
                      <Badge variant="warning" className="font-normal">
                        worst
                      </Badge>
                    )}
                  </span>
                </td>
                <td className="py-2 pr-4 text-right tabular-nums">{row.avg_qoe.toFixed(1)}</td>
                <td className="py-2 text-right tabular-nums">
                  {formatCount(row.customers_scored)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}
