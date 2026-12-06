import type { ResultRef } from './api/contracts'

export const newMaterialRoute = '/cabinet/articles/new'

export function resultRoute({ result_id, version }: ResultRef) {
  return '/results/' + encodeURIComponent(result_id) + '/versions/' + version
}
