'use client';

import { Bookmark } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { useSWRConfig } from 'swr';
import { Button } from '@/components/ui/button';
import { getErrorMessage } from '@/lib/errors';
import { api } from '@/services/api';

export function TripBookmarkButton({ tripId, bookmarked = false, compact = false }: {
  tripId: string;
  bookmarked?: boolean;
  compact?: boolean;
}) {
  const { mutate } = useSWRConfig();
  const [saving, setSaving] = useState(false);
  const action = bookmarked ? 'Remove bookmark' : 'Bookmark trip';

  async function toggle() {
    setSaving(true);
    try {
      await api.setTripBookmark(tripId, !bookmarked);
      await mutate((key) => Array.isArray(key) && (
        key[0] === 'trips' || key[0] === 'trip-summary' || (key[0] === 'trip' && key[1] === tripId)
      ));
    } catch (error) {
      toast.error(getErrorMessage(error, 'Could not update the trip bookmark.'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Button type="button" variant={compact ? 'ghost' : 'outline'} size={compact ? 'icon-sm' : 'default'}
      aria-label={action} aria-pressed={bookmarked} title={compact ? action : undefined}
      disabled={saving} onClick={() => void toggle()}>
      <Bookmark aria-hidden className={bookmarked ? 'fill-current text-primary' : undefined} />
      {!compact && (bookmarked ? 'Bookmarked' : 'Bookmark trip')}
    </Button>
  );
}
