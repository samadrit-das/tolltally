'use client';

import { PageHeader } from '@/components/shared/ui-kit';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { CostDriversTab } from './cost-drivers-tab';
import { EfficiencyTab } from './efficiency-tab';
import { GpsHealthTab } from './gps-health-tab';
import { RouteOpportunitiesTab } from './route-opportunities-tab';

export function IntelligenceView() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Toll Intelligence"
        description="Cost drivers, GPS health, unit efficiency, and estimated savings from recurring routes. Savings are estimates, not guaranteed reductions."
      />

      <Tabs defaultValue="cost-drivers" className="space-y-6">
        <TabsList className="h-auto flex-wrap">
          <TabsTrigger value="cost-drivers">Cost drivers</TabsTrigger>
          <TabsTrigger value="gps-health">GPS health</TabsTrigger>
          <TabsTrigger value="efficiency">Cost per km</TabsTrigger>
          <TabsTrigger value="opportunities">Route opportunities</TabsTrigger>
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
          <RouteOpportunitiesTab />
        </TabsContent>
      </Tabs>
    </div>
  );
}
