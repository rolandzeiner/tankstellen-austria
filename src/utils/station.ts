import type { Station } from "../types";
import { zonedClock } from "./tz";

// E-Control lists stations in Austria, so their opening hours are Austrian
// time whatever zone the dashboard is viewed from.
const STATION_TIME_ZONE = "Europe/Vienna";

// Returns true if the station is open but will close within 30 minutes.
// E-Control groups Mon–Fri under the "MO" day code.
export function isClosingSoon(station: Station, now: Date = new Date()): boolean {
  if (station.open === false) return false;
  const hours = station.opening_hours ?? [];
  if (!hours.length) return false;

  const local = zonedClock(STATION_TIME_ZONE).parts(now.getTime());
  const dayCode = local.weekday === 0 ? "SO" : local.weekday === 6 ? "SA" : "MO";

  const today = hours.find((h) => h.day === dayCode);
  if (!today || !today.to) return false;

  // 00:00→24:00 means 24/7 — never closing soon.
  if (today.from === "00:00" && today.to === "24:00") return false;

  const [hStr, mStr] = today.to.split(":");
  if (hStr === undefined || mStr === undefined) return false;
  const closeHour = parseInt(hStr, 10);
  const closeMin = parseInt(mStr, 10);
  if (!Number.isFinite(closeHour) || !Number.isFinite(closeMin)) return false;

  // Closing at 00:00 means midnight at the end of the day.
  const closing = closeHour * 60 + closeMin || 24 * 60;
  const minutesLeft = closing - (local.hour * 60 + local.minute);
  return minutesLeft > 0 && minutesLeft <= 30;
}
