// An invitation somebody opened before they were signed in.
//
// Kept so that signing in, signing up, or confirming an email address does
// not cost them the invitation: the first signed-in page they reach sends
// them back to it. One key, shared by the page that sets it and the frame
// that reads it, so the two cannot drift apart.

export const PENDING_INVITE_KEY = "sendox.pendingInvite";

/** Read the remembered invitation and forget it, so it is acted on once. */
export function takePendingInvite(): string | null {
  try {
    const token = localStorage.getItem(PENDING_INVITE_KEY);
    if (token) localStorage.removeItem(PENDING_INVITE_KEY);
    return token;
  } catch {
    return null;
  }
}
