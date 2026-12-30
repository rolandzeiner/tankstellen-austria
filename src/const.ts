// Must equal "version" in custom_components/tankstellen_austria/manifest.json:
// const.py reads its CARD_VERSION from there, and the version banner compares
// the two. If they differ, every user sees the reload banner and no reload can
// clear it. Bump both in the same commit; tests/test_card_version.py checks.
export const CARD_VERSION = "2.1.0";

export const DOMAIN = "tankstellen_austria";

// Backend safety interval between manual refreshes in dynamic mode.
export const DYNAMIC_MANUAL_COOLDOWN_MS = 2 * 60 * 1000;

// How long after a manual refresh the card looks for new data. The
// coordinator debounces a requested refresh by 15 s (`cooldown=15` in
// coordinator.py) and only then asks E-Control, so an earlier check would
// find the old state and show "no new data" on every press.
export const POST_REFRESH_CHECK_MS = 20 * 1000;

// How often the card refetches history (short so the sparkline picks up
// overnight price changes without needing a page reload).
export const HISTORY_REFRESH_MS = 30 * 60 * 1000;
