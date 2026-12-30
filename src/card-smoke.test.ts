/**
 * @vitest-environment happy-dom
 *
 * Component-level smoke coverage for the card and its editor.
 *
 * Three jobs, none of which a green build proves on its own:
 *
 * 1. **The decorator check.** The build and this suite both read
 *    `experimentalDecorators` / `useDefineForClassFields` out of
 *    tsconfig.json and lower Lit's legacy decorators from it. If that ever
 *    regresses, plain class fields shadow Lit's accessors, reactivity dies
 *    silently, and the build still succeeds. The `elementProperties` check
 *    proves the decorators ran; the render tests prove the accessors still
 *    trigger updates, since Lit's dev build throws on a shadowed field at
 *    the first update.
 *
 * 2. **Render-path coverage.** The card entrypoint carries most of the
 *    render logic and no other test imports it.
 *
 * 3. **Behaviour only the mounted card exposes**: the tab strip's keyboard
 *    pattern and a live state change appended to the chart.
 *
 * `ha-card`, `ha-icon` and friends are HA-provided elements that do not
 * exist here. happy-dom renders them as inert containers, which is fine:
 * this suite asserts that rendering completes and produces the expected
 * content, not that HA's own components behave.
 */

import type { LitElement } from "lit";
import { afterEach, beforeAll, describe, expect, it, vi } from "vite-plus/test";

import type { HomeAssistant, Station, TankstellenAustriaCardConfig } from "./types";
import { OPTION_DEFAULTS } from "./utils/config";

type Card = LitElement & {
  hass: HomeAssistant;
  setConfig: (c: unknown) => void;
  getCardSize: () => number;
  getGridOptions: () => { columns: number | "full"; rows: number | "auto" };
};

type Editor = LitElement & {
  hass: HomeAssistant;
  setConfig: (c: TankstellenAustriaCardConfig) => void;
};

beforeAll(async () => {
  await import("./tankstellen-austria-card");
});

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

const STATIONS: Station[] = [
  {
    name: "Teststation Nord",
    price: 1.539,
    open: true,
    distance_m: 1200,
    location: { address: "Teststraße 1", postalCode: "1010", city: "Wien" },
    opening_hours: [{ day: "MO", from: "06:00", to: "22:00" }],
    payment_methods: { cash: true, debit_card: true, others: ["Routex"] },
  },
  {
    name: "Teststation Süd",
    price: 1.589,
    open: true,
    distance_m: 400,
    location: { address: "Testgasse 2", postalCode: "1100", city: "Wien" },
  },
];

function hass(overrides: Partial<HomeAssistant> = {}): HomeAssistant {
  return {
    language: "en",
    states: {
      "sensor.tankstellen_diesel": {
        entity_id: "sensor.tankstellen_diesel",
        state: "1.539",
        last_updated: "2026-10-21T10:00:00+00:00",
        attributes: {
          friendly_name: "Diesel",
          fuel_type: "DIE",
          stations: STATIONS,
          attribution: "Datenquelle: E-Control",
        },
      },
      "light.kitchen": {
        entity_id: "light.kitchen",
        state: "on",
        attributes: {},
      },
    },
    callWS: vi.fn(async () => []),
    callService: vi.fn(async () => undefined),
    ...overrides,
  } as unknown as HomeAssistant;
}

/** The shadow root's markup without Lit's comment markers: a clone with
 *  the comment nodes removed, not a regex over the HTML string (CodeQL
 *  reads that as incomplete sanitisation; ladestellen does it this way). */
function markup(root: ShadowRoot): string {
  const host = document.createElement("div");
  for (const child of root.childNodes) host.append(child.cloneNode(true));
  const walker = document.createTreeWalker(host, NodeFilter.SHOW_COMMENT);
  const comments: Node[] = [];
  while (walker.nextNode()) comments.push(walker.currentNode);
  for (const c of comments) c.parentNode?.removeChild(c);
  return host.innerHTML;
}

async function mount<T extends LitElement>(tag: string, setup: (el: T) => void): Promise<T> {
  const el = document.createElement(tag) as T;
  setup(el);
  document.body.appendChild(el);
  await el.updateComplete;
  return el;
}

const text = (el: LitElement): string => el.shadowRoot?.textContent ?? "";

describe("custom element registration", () => {
  it.each(["tankstellen-austria-card", "tankstellen-austria-card-editor"])(
    "registers %s",
    (tag) => {
      expect(customElements.get(tag)).toBeTypeOf("function");
    },
  );

  it("advertises the card to the Lovelace picker", () => {
    const cards = (window as unknown as { customCards?: Array<{ type: string }> }).customCards;
    expect((cards ?? []).map((c) => c.type)).toContain("tankstellen-austria-card");
  });
});

describe("Lit reactive properties survive decorator lowering", () => {
  it.each([
    ["tankstellen-austria-card", ["hass", "_config", "_activeTab"]],
    ["tankstellen-austria-card-editor", ["hass"]],
  ])("%s declares %j", (tag, expected) => {
    const ctor = customElements.get(tag) as unknown as {
      elementProperties?: Map<string | symbol, unknown>;
    };
    const props = [...(ctor.elementProperties?.keys() ?? [])].map(String);
    for (const name of expected) expect(props).toContain(name);
  });
});

describe("tankstellen-austria-card", () => {
  it("rejects a config that is not an object, or entities of the wrong shape", () => {
    const el = document.createElement("tankstellen-austria-card") as Card;
    expect(() => el.setConfig(null)).toThrow("config must be an object");
    expect(() => el.setConfig([])).toThrow("config must be an object");
    expect(() => el.setConfig({ type: "x", entities: 42 })).toThrow(
      "config.entities must be a string or array of entity IDs",
    );
  });

  it("declares its grid options and card size", () => {
    const el = document.createElement("tankstellen-austria-card") as Card;
    expect(el.getGridOptions()).toMatchObject({ columns: 12, rows: "auto" });
    // No config or hass yet: five stations, sparkline and tip assumed.
    expect(el.getCardSize()).toBe(13);
  });

  it("sizes itself from the stations the sensor has", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x" });
      e.hass = hass();
    });
    // 137 + 80 + 83 (the three fact rows) + 2 × 62 = 424 px.
    expect(el.getCardSize()).toBe(9);
  });

  it("reflects the layout HA sets, so the grid-cell rules can match", () => {
    const ctor = customElements.get("tankstellen-austria-card") as unknown as typeof LitElement;
    expect(ctor.getPropertyOptions("layout").reflect).toBe(true);
  });

  it("puts the version banner first in the card, and leaves it out of the edit-dialog preview", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x" });
      e.hass = hass();
    });
    const card = () => el.shadowRoot?.querySelector("ha-card");
    expect(card()?.firstElementChild?.localName).toMatch(/^rz-version-banner-r\d+$/);
    (el as unknown as { preview: boolean }).preview = true;
    await el.updateComplete;
    expect(card()?.firstElementChild?.localName).not.toMatch(/^rz-version-banner/);
  });

  it("shows the loading state before hass arrives", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => e.setConfig({ type: "x" }));
    expect(el.shadowRoot?.querySelector('.empty[role="status"]')).not.toBeNull();
  });

  it("auto-discovers its sensors and renders their stations", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x" });
      e.hass = hass();
    });
    expect(text(el)).toContain("Teststation Nord");
    expect(text(el)).toContain("Teststation Süd");
  });

  it("shows the E-Control attribution", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x" });
      e.hass = hass();
    });
    expect(text(el)).toContain("E-Control");
  });

  it("lists the nearest station first with sort_by_distance", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", sort_by_distance: true });
      e.hass = hass();
    });
    const t = text(el);
    expect(t.indexOf("Teststation Süd")).toBeLessThan(t.indexOf("Teststation Nord"));
  });

  it("shows the no-data state when there is no sensor to discover", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x" });
      e.hass = hass({ states: {} });
    });
    expect(el.shadowRoot?.querySelector(".empty:not([role])")).not.toBeNull();
    expect(el.shadowRoot?.querySelector("ha-alert")).toBeNull();
  });

  it("names each configured sensor that is gone, beside the ones that are there", async () => {
    const alerts = (el: Card): (string | undefined)[] =>
      [...el.shadowRoot!.querySelectorAll('ha-alert[alert-type="warning"]')].map((a) =>
        a.textContent?.trim(),
      );
    const mountWith = (entities: string[], language = "en"): Promise<Card> =>
      mount<Card>("tankstellen-austria-card", (e) => {
        e.setConfig({ type: "x", entities });
        e.hass = hass({ language });
      });

    const none = await mountWith(["sensor.gone", "sensor.also_gone"]);
    expect(alerts(none)).toEqual([
      "Entity not available: sensor.gone",
      "Entity not available: sensor.also_gone",
    ]);
    expect(text(none)).not.toContain("No data available");

    const some = await mountWith(["sensor.tankstellen_diesel", "sensor.gone"], "de");
    expect(alerts(some)).toEqual(["Entität nicht verfügbar: sensor.gone"]);
    expect(some.shadowRoot!.querySelectorAll(".st")).toHaveLength(STATIONS.length);

    // It goes once the sensor is back.
    const back = hass({ language: "de" });
    back.states["sensor.gone"] = back.states["sensor.tankstellen_diesel"]!;
    some.hass = back;
    await some.updateComplete;
    expect(alerts(some)).toEqual([]);
  });

  it("re-renders for a tracked sensor and ignores unrelated state changes", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"] });
      e.hass = hass();
    });
    // The first render kicks off the history fetch and the version probe;
    // let both land (each may re-render once) before counting renders.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await el.updateComplete;
    const render = vi.spyOn(el as unknown as { render: () => unknown }, "render");

    const unrelated = hass();
    unrelated.states = {
      ...el.hass.states,
      "light.kitchen": { ...el.hass.states["light.kitchen"]!, state: "off" },
    };
    el.hass = unrelated;
    await el.updateComplete;
    expect(render).not.toHaveBeenCalled();

    const tracked = hass();
    tracked.states = {
      ...el.hass.states,
      "sensor.tankstellen_diesel": {
        ...el.hass.states["sensor.tankstellen_diesel"]!,
        state: "1.499",
      },
    };
    el.hass = tracked;
    await el.updateComplete;
    expect(render).toHaveBeenCalledOnce();
  });

  it("renders a car row with its fill-up cost when cars are configured", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({
        type: "x",
        show_cars: true,
        cars: [{ name: "Golf", fuel_type: "DIE", tank_size: 50, consumption: 6 }],
      });
      e.hass = hass();
    });
    expect(text(el)).toContain("Golf");
  });

  it("draws the sparkline once history arrives", async () => {
    // Hourly prices over the last week, in the minimal-response shape.
    const now = Date.now() / 1000;
    const points = Array.from({ length: 24 * 7 }, (_, i) => ({
      lu: now - (24 * 7 - i) * 3600,
      s: (1.5 + 0.05 * Math.sin(i / 4)).toFixed(3),
    }));
    const callWS = vi.fn(async (msg: { type: string; entity_ids?: string[] }) =>
      msg.type === "history/history_during_period" ? { [msg.entity_ids?.[0] ?? ""]: points } : {},
    );
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_sparkline"] });
      const h = hass({ callWS } as unknown as Partial<HomeAssistant>);
      h.states["sensor.tankstellen_sparkline"] = {
        ...h.states["sensor.tankstellen_diesel"]!,
        entity_id: "sensor.tankstellen_sparkline",
      };
      e.hass = h;
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    await el.updateComplete;
    expect(callWS).toHaveBeenCalledWith(
      expect.objectContaining({ type: "history/history_during_period" }),
    );
    const chart = el.shadowRoot?.querySelector<LitElement>("tankstellen-austria-sparkline");
    await chart?.updateComplete;
    expect(chart?.shadowRoot?.querySelector("svg.sparkline path")).not.toBeNull();
  });

  it("shows brand initials in the rank tile with stations.brand", async () => {
    const tiles = async (config: Record<string, unknown>) => {
      const h = hass();
      h.states["sensor.tankstellen_diesel"]!.attributes.stations = [
        { name: "JET TANKSTELLE", price: 1.5, open: true },
        { name: "Landforst Obdach", price: 1.6, open: true },
      ];
      const el = await mount<Card>("tankstellen-austria-card", (e) => {
        e.setConfig({ type: "x", ...config });
        e.hass = h;
      });
      const found = [...el.shadowRoot!.querySelectorAll<HTMLElement>(".st-tile")];
      el.remove();
      return found.map((t) => [
        t.textContent?.trim(),
        t.style.getPropertyValue("--tankst-tile-bg"),
      ]);
    };
    expect(await tiles({})).toEqual([
      ["1", ""],
      ["2", ""],
    ]);
    expect(await tiles({ stations: { brand: true } })).toEqual([
      ["JET", "#ffb700"],
      ["LO", ""],
    ]);
    // The brand tile doesn't need the rank switched on; with both off
    // there is no tile.
    expect(await tiles({ stations: { index: false, brand: true } })).toEqual([
      ["JET", "#ffb700"],
      ["LO", ""],
    ]);
    expect(await tiles({ stations: { index: false } })).toEqual([]);
  });

  it("puts each station on its brand's plate with stations.row_style", async () => {
    const plates = async (row_style?: string) => {
      const h = hass();
      h.states["sensor.tankstellen_diesel"]!.attributes.stations = [
        { name: "JET TANKSTELLE", price: 1.5, open: true },
        { name: "Landforst Obdach", price: 1.6, open: true },
      ];
      const el = await mount<Card>("tankstellen-austria-card", (e) => {
        e.setConfig({ type: "x", stations: row_style ? { row_style } : {} });
        e.hass = h;
      });
      const list = el.shadowRoot!.querySelector(".stations")!;
      const found = {
        plates: list.classList.contains("plates"),
        rows: [...list.querySelectorAll<HTMLElement>(".st")].map((li) => [
          [...li.classList].filter((c) => c.startsWith("plate-")).join(" "),
          li.style.getPropertyValue("--tankst-row-bg"),
        ]),
      };
      el.remove();
      return found;
    };
    const plain = {
      plates: false,
      rows: [
        ["", ""],
        ["", ""],
      ],
    };
    expect(await plates()).toEqual(plain);
    expect(await plates("plain")).toEqual(plain);
    expect(await plates("sparkly")).toEqual(plain);
    // An unknown brand gets a plate, but never a brand's colour.
    expect(await plates("brand")).toEqual({
      plates: true,
      rows: [
        ["plate-brand", "#ffb700"],
        ["", ""],
      ],
    });
    expect(await plates("gradient")).toEqual({
      plates: true,
      rows: [
        ["plate-fade", "#ffb700"],
        ["", ""],
      ],
    });
  });

  it("draws round rank tiles with stations.tile_shape: circle", async () => {
    const circles = async (stations: Record<string, unknown>) => {
      const el = await mount<Card>("tankstellen-austria-card", (e) => {
        e.setConfig({ type: "x", stations });
        e.hass = hass();
      });
      const found = [...el.shadowRoot!.querySelectorAll(".st-tile")].map((t) =>
        t.classList.contains("circle"),
      );
      el.remove();
      return found;
    };
    expect((await circles({})).every((c) => !c)).toBe(true);
    for (const stations of [{ tile_shape: "circle" }, { tile_shape: "circle", brand: true }]) {
      const found = await circles(stations);
      expect(found.length).toBeGreaterThan(0);
      expect(found.every(Boolean)).toBe(true);
    }
  });

  it("renders an unset config like one with every default spelled out", async () => {
    // OPTION_DEFAULTS is what the editor draws on unset toggles; the card's
    // render code holds its own defaults. A wrong entry in the table would
    // show the user a toggle in the opposite state of the card.
    // Only Date is frozen, so both renders share one 7-day window while
    // setTimeout still runs.
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-11-01T12:00:00Z") });
    const now = Date.now() / 1000;
    const points = Array.from({ length: 24 * 9 }, (_, i) => ({
      lu: now - (24 * 9 - i) * 3600,
      s: (1.5 + 0.05 * Math.sin(i / 4)).toFixed(3),
    }));
    const callWS = vi.fn(async (msg: { type: string; entity_ids?: string[] }) =>
      msg.type === "history/history_during_period" ? { [msg.entity_ids?.[0] ?? ""]: points } : {},
    );
    const render = async (config: Record<string, unknown>): Promise<string> => {
      const el = await mount<Card>("tankstellen-austria-card", (e) => {
        e.setConfig({ type: "x", entities: ["sensor.tankstellen_defaults"], ...config });
        const h = hass({ callWS } as unknown as Partial<HomeAssistant>);
        h.states["sensor.tankstellen_defaults"] = {
          ...h.states["sensor.tankstellen_diesel"]!,
          entity_id: "sensor.tankstellen_defaults",
        };
        e.hass = h;
      });
      await new Promise((resolve) => setTimeout(resolve, 0));
      await el.updateComplete;
      // The chart renders in its own shadow root; its gradient id and
      // Lit's markers differ per mount.
      const chart = el.shadowRoot!.querySelector<LitElement>("tankstellen-austria-sparkline");
      await chart?.updateComplete;
      const html =
        `${markup(el.shadowRoot!)}${chart?.shadowRoot ? markup(chart.shadowRoot) : ""}`.replaceAll(
          /spark-grad-\w+/g,
          "spark-grad",
        );
      el.remove();
      return html;
    };
    const bare = await render({});
    expect(bare).toContain("sparkline");
    expect(await render(structuredClone(OPTION_DEFAULTS))).toBe(bare);
    vi.useRealTimers();
  });

  it("survives a station payload missing optional fields", async () => {
    const bare = hass();
    bare.states["sensor.tankstellen_diesel"]!.attributes = {
      fuel_type: "DIE",
      stations: [{ name: "Bare" }],
    };
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x" });
      e.hass = bare;
    });
    expect(text(el)).toContain("Bare");
  });
});

describe("E-Control maintenance notice", () => {
  // Written during the 2026-09-26/27 maintenance window, which no one can
  // stage on demand: this suite is the only check the wiring still works.
  // An unavailable entity has no attributes and an entry in setup retry has
  // none at all, so the card asks the backend over the api_status command,
  // and only while a sensor it shows is unavailable.
  const unavailable = (maintenance: boolean) => {
    const callWS = vi.fn(async (msg: { type: string }) =>
      msg.type === "tankstellen_austria/api_status" ? { maintenance } : [],
    );
    const h = hass({ callWS } as unknown as Partial<HomeAssistant>);
    h.states["sensor.tankstellen_diesel"] = {
      entity_id: "sensor.tankstellen_diesel",
      state: "unavailable",
      attributes: { friendly_name: "Diesel" },
    } as HomeAssistant["states"][string];
    return { h, callWS };
  };
  const statusCalls = (callWS: ReturnType<typeof vi.fn>) =>
    callWS.mock.calls.filter(([msg]) => msg.type === "tankstellen_austria/api_status").length;
  const settle = async (el: LitElement) => {
    await new Promise((resolve) => setTimeout(resolve, 0));
    await el.updateComplete;
  };
  const notice = (el: LitElement) => el.shadowRoot?.querySelector('ha-alert[alert-type="info"]');

  it("says E-Control is down for maintenance while the sensor is unavailable", async () => {
    const { h, callWS } = unavailable(true);
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"] });
      e.hass = h;
    });
    await settle(el);
    expect(statusCalls(callWS)).toBeGreaterThan(0);
    expect(notice(el)?.textContent).toContain("down for maintenance");
  });

  it("shows no maintenance notice for an ordinary outage", async () => {
    const { h } = unavailable(false);
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"] });
      e.hass = h;
    });
    await settle(el);
    expect(notice(el)).toBeNull();
  });

  it("never asks while every sensor has data", async () => {
    const callWS = vi.fn(async () => []);
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"] });
      e.hass = hass({ callWS } as unknown as Partial<HomeAssistant>);
    });
    await settle(el);
    expect(statusCalls(callWS)).toBe(0);
  });

  it("notices maintenance that starts while the dashboard is open", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"] });
      e.hass = hass();
    });
    await settle(el);
    expect(notice(el)).toBeNull();

    const { h, callWS } = unavailable(true);
    el.hass = h;
    await settle(el);
    expect(statusCalls(callWS)).toBeGreaterThan(0);
    expect(notice(el)?.textContent).toContain("down for maintenance");
  });

  it("drops the notice once prices are back", async () => {
    const { h } = unavailable(true);
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"] });
      e.hass = h;
    });
    await settle(el);
    expect(notice(el)).not.toBeNull();

    el.hass = hass();
    await settle(el);
    expect(notice(el)).toBeNull();
    expect(text(el)).toContain("Teststation Nord");
  });
});

describe("unreachable notice", () => {
  // An outage used to read as "No data available", which is what a sensor
  // with nothing to report says too, so a dead API looked like a broken
  // install. Independent of the maintenance alert above.
  const unavailable = (): HomeAssistant => {
    const h = hass();
    h.states["sensor.tankstellen_diesel"] = {
      entity_id: "sensor.tankstellen_diesel",
      state: "unavailable",
      attributes: { friendly_name: "Diesel" },
    } as HomeAssistant["states"][string];
    return h;
  };
  const mountWith = (h: HomeAssistant, config: Record<string, unknown> = {}) =>
    mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"], ...config });
      e.hass = h;
    });

  it("says it can't reach E-Control when the sensor is unavailable", async () => {
    const el = await mountWith(unavailable());
    const notice = el.shadowRoot!.querySelector(".empty");
    expect(notice?.querySelector(".empty-title")?.textContent?.trim()).toBe(
      "Can't reach E-Control",
    );
    expect(notice?.getAttribute("role")).toBe("status");
    expect(text(el)).not.toContain("No data available");
  });

  it("shows the notice with the station list hidden too", async () => {
    const el = await mountWith(unavailable(), { max_stations: 0 });
    expect(text(el)).toContain("Can't reach E-Control");
  });

  it("still says no data for an available sensor without stations", async () => {
    const h = hass();
    h.states["sensor.tankstellen_diesel"]!.attributes.stations = [];
    const el = await mountWith(h);
    expect(text(el)).toContain("No data available");
    expect(text(el)).not.toContain("Can't reach");
  });

  it("follows the card's language", async () => {
    const el = await mountWith(unavailable(), { language: "de" });
    expect(text(el)).toContain("Keine Verbindung zur E-Control");
  });

  it("follows a language switch that touched no sensor", async () => {
    // A profile language switch leaves every state object as it was; the
    // re-render gate used to skip it and keep the old text.
    const h = unavailable();
    const el = await mountWith(h);
    // Let the history fetch started at mount land first: its _history update
    // would otherwise ride along with the switch and pass the gate on its own.
    await new Promise((r) => setTimeout(r, 0));
    await el.updateComplete;
    expect(text(el)).toContain("Can't reach E-Control");
    el.hass = { ...h, language: "de" };
    await el.updateComplete;
    expect(text(el)).toContain("Keine Verbindung zur E-Control");
  });
});

describe("profile switches that touch no sensor", () => {
  // The history fetch started at mount updates _history, which would carry
  // the switch through the re-render gate on its own; let it land first.
  async function settled(h: HomeAssistant, config: Record<string, unknown> = {}): Promise<Card> {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: ["sensor.tankstellen_diesel"], ...config });
      e.hass = h;
    });
    await new Promise((r) => setTimeout(r, 0));
    await el.updateComplete;
    return el;
  }

  it("turns the adaptive logo with the theme", async () => {
    // The silhouette is black on a light theme and white on a dark one. The
    // gate used to skip a theme switch, which left it black on a dark card
    // until the next price update.
    const h = hass({ themes: { darkMode: false } });
    const el = await settled(h, { footer: { adaptive_logo: true } });
    const logo = (): string => el.shadowRoot!.querySelector(".brand-logo")!.className;
    expect(logo()).toContain("adaptive-light");
    el.hass = { ...h, themes: { darkMode: true } };
    await el.updateComplete;
    expect(logo()).toContain("adaptive-dark");
  });

  it("re-renders when the profile's time format changes", async () => {
    const h = hass({ locale: { language: "en", time_format: "24" } });
    const el = await settled(h);
    const render = vi.spyOn(el as unknown as { render: () => unknown }, "render");
    el.hass = { ...h, locale: { language: "en", time_format: "12" } };
    await el.updateComplete;
    expect(render).toHaveBeenCalledTimes(1);
  });

  it("still ignores a hass that changed nothing the card shows", async () => {
    const h = hass({ themes: { darkMode: false }, locale: { language: "en" } });
    const el = await settled(h);
    const render = vi.spyOn(el as unknown as { render: () => unknown }, "render");
    el.hass = { ...h, states: { ...h.states, "light.kitchen": { ...h.states["light.kitchen"]! } } };
    await el.updateComplete;
    expect(render).not.toHaveBeenCalled();
  });
});

describe("tankstellen-austria-card-editor", () => {
  it("renders with a config and hass", async () => {
    const el = await mount<Editor>("tankstellen-austria-card-editor", (e) => {
      e.hass = hass();
      e.setConfig({ type: "custom:tankstellen-austria-card" });
    });
    expect(el.shadowRoot?.childElementCount).toBeGreaterThan(0);
  });
});

describe("fuel tabs", () => {
  function twoFuels(): HomeAssistant {
    const h = hass();
    h.states["sensor.tankstellen_super"] = {
      ...h.states["sensor.tankstellen_diesel"]!,
      entity_id: "sensor.tankstellen_super",
      attributes: { ...h.states["sensor.tankstellen_diesel"]!.attributes, fuel_type: "SUP" },
    };
    return h;
  }

  const tabs = (el: Card): HTMLButtonElement[] =>
    Array.from(el.shadowRoot?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? []);
  const selected = (el: Card): number =>
    tabs(el).findIndex((t) => t.getAttribute("aria-selected") === "true");

  async function press(el: Card, index: number, key: string): Promise<void> {
    tabs(el)[index]!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    await el.updateComplete;
  }

  it("move with the arrow keys, wrapping, and jump with Home and End", async () => {
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({
        type: "x",
        entities: ["sensor.tankstellen_diesel", "sensor.tankstellen_super"],
      });
      e.hass = twoFuels();
    });
    expect(tabs(el)).toHaveLength(2);
    expect(selected(el)).toBe(0);
    // The tab pattern whole: a named list, and one panel named by its tab.
    const root = el.shadowRoot!;
    const panel = root.querySelector('[role="tabpanel"]')!;
    expect(root.querySelector('[role="tablist"]')!.getAttribute("aria-label")).toBe("Fuel types");
    expect(tabs(el).map((t) => t.getAttribute("aria-controls"))).toEqual([panel.id, panel.id]);
    expect(panel.getAttribute("aria-labelledby")).toBe(tabs(el)[0]!.id);
    await press(el, 0, "ArrowRight");
    expect(selected(el)).toBe(1);
    expect(panel.getAttribute("aria-labelledby")).toBe(tabs(el)[1]!.id);
    await press(el, 1, "ArrowRight");
    expect(selected(el)).toBe(0);
    await press(el, 0, "ArrowLeft");
    expect(selected(el)).toBe(1);
    await press(el, 1, "Home");
    expect(selected(el)).toBe(0);
    await press(el, 0, "End");
    expect(selected(el)).toBe(1);
    // Any other key is left to the browser.
    await press(el, 1, "Tab");
    expect(selected(el)).toBe(1);
    // Focus follows the selection once the re-render has landed.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(el.shadowRoot?.activeElement).toBe(tabs(el)[1]);
  });
});

describe("live price changes", () => {
  const id = "sensor.tankstellen_live";

  function historyOf(points: Array<{ lu: number; s: string }>) {
    return vi.fn(async (msg: { type: string; entity_ids?: string[] }) =>
      msg.type === "history/history_during_period" ? { [msg.entity_ids?.[0] ?? ""]: points } : {},
    );
  }

  async function mounted(
    callWS: ReturnType<typeof historyOf>,
  ): Promise<{ el: Card; h: HomeAssistant }> {
    const h = hass({ callWS } as unknown as Partial<HomeAssistant>);
    h.states[id] = { ...h.states["sensor.tankstellen_diesel"]!, entity_id: id };
    const el = await mount<Card>("tankstellen-austria-card", (e) => {
      e.setConfig({ type: "x", entities: [id] });
      e.hass = h;
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    await el.updateComplete;
    return { el, h };
  }

  const chartPoints = async (el: Card): Promise<Array<{ time: number; value: number }>> => {
    const chart = el.shadowRoot?.querySelector<
      LitElement & { points: Array<{ time: number; value: number }> }
    >("tankstellen-austria-sparkline");
    await chart?.updateComplete;
    return chart?.points ?? [];
  };

  function withState(h: HomeAssistant, state: string, lastChanged: string): HomeAssistant {
    return {
      ...h,
      states: { ...h.states, [id]: { ...h.states[id]!, state, last_changed: lastChanged } },
    };
  }

  it("appends a changed sensor state to the chart before the next refetch", async () => {
    const now = Date.now();
    const points = Array.from({ length: 48 }, (_, i) => ({
      lu: (now - (48 - i) * 3_600_000) / 1000,
      s: "1.539",
    }));
    const { el, h } = await mounted(historyOf(points));
    expect(await chartPoints(el)).toHaveLength(48);

    // Same state object again: nothing to append.
    el.hass = { ...h };
    await el.updateComplete;
    expect(await chartPoints(el)).toHaveLength(48);

    // A non-numeric state is not a price.
    el.hass = withState(h, "unavailable", new Date(now + 1000).toISOString());
    await el.updateComplete;
    expect(await chartPoints(el)).toHaveLength(48);

    // The same price again is not a change the recorder would keep either.
    el.hass = withState(h, "1.539", new Date(now + 2000).toISOString());
    await el.updateComplete;
    expect(await chartPoints(el)).toHaveLength(48);

    el.hass = withState(h, "1.599", new Date(now + 3000).toISOString());
    await el.updateComplete;
    const after = await chartPoints(el);
    expect(after).toHaveLength(49);
    expect(after[48]).toEqual({ time: now + 3000, value: 1.599 });
  });
});

describe("card picker suggestion", () => {
  type Suggest = (h: HomeAssistant, entityId: string) => { config: Record<string, unknown> } | null;

  const suggest = (entityId: string, platform: string, translation_key: string) => {
    const { customCards } = window as unknown as {
      customCards: Array<{ type: string; getEntitySuggestion: Suggest }>;
    };
    const entry = customCards.find((c) => c.type === "tankstellen-austria-card")!;
    return entry.getEntitySuggestion(
      hass({ entities: { [entityId]: { platform, translation_key } } }),
      entityId,
    );
  };

  it("offers the card for this integration's price sensors", () => {
    expect(suggest("sensor.home_diesel", "tankstellen_austria", "fuel_die")).toEqual({
      config: { type: "custom:tankstellen-austria-card", entities: ["sensor.home_diesel"] },
    });
  });

  it("stays out of the way for anything else", () => {
    expect(suggest("sensor.other", "template", "fuel_die")).toBeNull();
    expect(
      suggest("sensor.home_next_cheap_window", "tankstellen_austria", "next_cheap_window"),
    ).toBeNull();
    expect(
      suggest("binary_sensor.home_cheap_window", "tankstellen_austria", "cheap_window"),
    ).toBeNull();
  });
});
