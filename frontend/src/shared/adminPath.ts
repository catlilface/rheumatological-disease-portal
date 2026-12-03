const reserved = new Set(
  'api assets scalar _demo policy images about cabinet community doctor documents library moderation reports results screening shared-report'.split(
    ' ',
  ),
)

// A literal, same-origin SPA path, never a URL or a React Router pattern.
export function validateAdminPath(value: string) {
  if (
    value.length > 200 ||
    !/^(\/[A-Za-z0-9_-]+)+$/.test(value) ||
    reserved.has(value.split('/')[1].toLowerCase())
  ) {
    throw new Error(
      'PORTAL_ADMIN_PATH must be an unused absolute path, e.g. /staff/console',
    )
  }
  return value
}
