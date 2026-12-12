'use client';

import { PageHeader } from '@/components/shared/ui-kit';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { CostDriversTab } from './cost-drivers-tab';
import { EfficiencyTab } from './efficiency-tab';
import { GpsHealthTab } from './gps-health-tab';
import { RouteOpportunitiesTab } from './route-opportunities-tab';
import { Day3AnalysisTab } from './day3-analysis-tab';
import { isHttpMode } from '@/services/api';

export function IntelligenceView() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Toll Intelligence"
        description={isHttpMode ? 'Compare route strategies and explore toll costs, GPS health, and unit efficiency.' : 'Cost drivers, GPS health, unit efficiency, and estimated savings from recurring routes.'}
      />

      <Tabs defaultValue="cost-drivers" className="space-y-6">
        <TabsList className="h-auto flex-wrap">
          <TabsTrigger value="cost-drivers">Cost drivers</TabsTrigger>
          <TabsTrigger value="gps-health">GPS health</TabsTrigger>
          <TabsTrigger value="efficiency">Cost per km</TabsTrigger>
          <TabsTrigger value="opportunities">{isHttpMode ? 'Route strategy analysis' : 'Route opportunities'}</TabsTrigger>
        </TabsList>
        <TabsContent value="cost-drivers">
          <CostDriversTab />
        </TabsContent>
        <TabsContent value="gps-health">
          <GpsHealthTab />
        </TabsContent>
        <TabsContent value="efficiency">
          <EfficiencyTab />
        </TabsContent>
        <TabsContent value="opportunities">
          {isHttpMode ? <Day3AnalysisTab /> : <RouteOpportunitiesTab />}
        </TabsContent>
      </Tabs>
    </div>
  );
}
