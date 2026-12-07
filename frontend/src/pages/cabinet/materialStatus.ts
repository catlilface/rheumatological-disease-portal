import type { MaterialRevision } from '@shared/api/contracts'

export const materialStates = {
  draft: 'Черновик',
  under_review: 'На проверке',
  approved: 'Одобрен',
  published: 'Опубликован',
  rejected: 'Отклонён',
}

export function materialStatusTone(status: MaterialRevision['status']) {
  if (status === 'published' || status === 'approved') return 'positive'
  if (status === 'under_review' || status === 'rejected') return 'attention'
  return 'neutral'
}
