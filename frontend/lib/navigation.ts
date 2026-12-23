import {
  CloudUpload,
  FileText,
  LayoutDashboard,
  Receipt,
  Route,
  ScanLine,
  SlidersHorizontal,
  Search,
  Truck,
  type LucideIcon,
} from 'lucide-react';

export interface NavItem {
  href: string;
  label: string;
  description: string;
  icon: LucideIcon;
  usesDateRange: boolean;
}

export const NAV_ITEMS: NavItem[] = [
  {
    href: '/',
    label: 'Dashboard',
    description: 'Monitor your fleet toll performance',
    icon: LayoutDashboard,
    usesDateRange: true,
  },
  {
    href: '/transactions',
    label: 'Transactions',
    description: 'Calculated toll transactions across the fleet',
    icon: Receipt,
    usesDateRange: true,
  },
  {
    href: '/tollmatch',
    label: 'TollMatch',
    description: 'Reconcile invoice charges with calculated tolls',
    icon: ScanLine,
    usesDateRange: false,
  },
  {
    href: '/trips',
    label: 'Trips',
    description: 'GPS-derived trips, toll crossings and data quality',
    icon: Route,
    usesDateRange: true,
  },
  {
    href: '/units',
    label: 'Units',
    description: 'Per-vehicle utilization and toll expense',
    icon: Truck,
    usesDateRange: true,
  },
  {
    href: '/vehicles',
    label: 'Vehicle Settings',
    description: 'Vehicle configuration, axles and status',
    icon: SlidersHorizontal,
    usesDateRange: false,
  },
  {
    href: '/imports',
    label: 'Data Imports',
    description: 'Vehicle and GPS file imports and processing pipeline',
    icon: CloudUpload,
    usesDateRange: false,
  },
  {
    href: '/toll-explorer',
    label: 'Toll Explorer',
    description: 'Browse tolls and trips by date or vehicle',
    icon: Search,
    usesDateRange: false,
  },
  {
    href: '/reports',
    label: 'Reports',
    description: 'Preview and download CSV reports',
    icon: FileText,
    usesDateRange: true,
  },
];

export function findNavItem(pathname: string): NavItem {
  return (
    NAV_ITEMS.find((item) => item.href === pathname) ??
    NAV_ITEMS.find((item) => item.href !== '/' && pathname.startsWith(item.href)) ??
    NAV_ITEMS[0]
  );
}
