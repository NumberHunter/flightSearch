import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { proxy } from "./proxy";

const KEY = "a-long-enough-test-key";

const visit = (path: string, cookie?: string, headers: Record<string, string> = {}) =>
  proxy(
    new NextRequest(`http://localhost:3000${path}`, {
      headers: cookie === undefined ? headers : { ...headers, cookie: `access=${cookie}` },
    }),
  );
const passed = (response: Response) => response.headers.get("x-middleware-next") === "1";
const enter = () => visit(`/enter/${KEY}`).cookies.get("access")!.value;

beforeEach(() => {
  vi.stubEnv("ACCESS_KEY", KEY);
  vi.stubEnv("REQUIRE_ACCESS_KEY", "1");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("the secret link", () => {
  it("lets the browser in from then on", () => {
    const welcome = visit(`/enter/${KEY}`);

    expect(welcome.status).toBe(303);
    expect(welcome.headers.get("location")).toBe("http://localhost:3000/");
    const cookie = welcome.cookies.get("access")!;
    expect(cookie.httpOnly).toBe(true);
    expect(cookie.value).not.toContain(KEY);
    expect(passed(visit("/", cookie.value))).toBe(true);
    expect(passed(visit("/api/searches", cookie.value))).toBe(true);
  });

  it("marks the cookie as https-only when the site is on https", () => {
    const secure = visit(`/enter/${KEY}`, undefined, { "x-forwarded-proto": "https" });
    expect(secure.cookies.get("access")!.secure).toBe(true);
  });

  it.each(["/", "/api/places", "/api/docs", "/_next/static/a.js", "/enter/", "/enter/wrong"])(
    "hides %s from everyone else",
    (path) => {
      expect(visit(path).status).toBe(404);
      expect(visit(path, "wrong").status).toBe(404);
      expect(visit(path, KEY).status).toBe(404);
    },
  );

  it("stops working when the key changes", () => {
    const old = enter();
    vi.stubEnv("ACCESS_KEY", "another-long-test-key");
    expect(visit("/", old).status).toBe(404);
    expect(visit(`/enter/${KEY}`).status).toBe(404);
  });
});

describe("without a usable key", () => {
  it.each(["", "short"])("a deployment stays closed (%j)", (key) => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    vi.stubEnv("ACCESS_KEY", key);
    expect(visit("/").status).toBe(404);
    expect(visit(`/enter/${key}`).status).toBe(404);
    expect(log).toHaveBeenCalled();
  });

  it("is open on your own computer", () => {
    vi.stubEnv("ACCESS_KEY", "");
    vi.stubEnv("REQUIRE_ACCESS_KEY", "");
    expect(passed(visit("/"))).toBe(true);
  });
});

it("asks search engines to stay away", () => {
  expect(visit("/").headers.get("x-robots-tag")).toBe("noindex, nofollow");
  expect(visit("/", enter()).headers.get("x-robots-tag")).toBe("noindex, nofollow");
});
