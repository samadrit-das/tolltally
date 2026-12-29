'use client';

import { useEffect, useState } from 'react';

export function usePagedSearch() {
  const [search, setSearch] = useState('');
  const [filters, setFilters] = useState({ page: 1, search: '' });

  useEffect(() => {
    const term = search.trim();
    if (term === filters.search) return;
    const timer = window.setTimeout(() => setFilters({ page: 1, search: term }), 250);
    return () => window.clearTimeout(timer);
  }, [search, filters.search]);

  return {
    search, setSearch, filters,
    setPage: (page: number) => setFilters((current) => ({ ...current, page })),
  };
}
