/** Lets in only people who have opened the secret link, /enter/<ACCESS_KEY>.
 *
 * The link leaves a cookie in the browser, and every other request needs that cookie. The
 * cookie depends on the key, so changing ACCESS_KEY shuts out everyone with the old link.
 * With no ACCESS_KEY the site is open, for local use; REQUIRE_ACCESS_KEY, which the
 * Dockerfile sets, closes it instead, so a deployment can't be left open by mistake.
 */

import { createHash, timingSafeEqual } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";

const COOKIE = "access";
const ENTER = "/enter/";
const SHORTEST_KEY = 16;
const COOKIE_SECONDS = 400 * 24 * 60 * 60; // the longest browsers allow

export function proxy(request: NextRequest): NextResponse {
  const response = answer(request);
  response.headers.set("X-Robots-Tag", "noindex, nofollow");
  return response;
}

function answer(request: NextRequest): NextResponse {
  const key = process.env.ACCESS_KEY ?? "";
  if (!key && !process.env.REQUIRE_ACCESS_KEY) return NextResponse.next();
  if (key.length < SHORTEST_KEY) {
    console.error(`ACCESS_KEY must have at least ${SHORTEST_KEY} characters; nobody can get in.`);
    return notFound();
  }

  const pass = hash(key);
  const { pathname } = request.nextUrl;
  if (pathname.startsWith(ENTER) && same(hash(pathname.slice(ENTER.length)), pass)) {
    // Next.js sends this as just "/", so it doesn't matter that a server behind a host's
    // proxy doesn't know its own public address.
    const welcome = NextResponse.redirect(new URL("/", request.nextUrl), 303);
    welcome.cookies.set(COOKIE, pass, {
      httpOnly: true,
      sameSite: "lax",
      secure: request.headers.get("x-forwarded-proto") === "https",
      maxAge: COOKIE_SECONDS,
    });
    welcome.headers.set("Cache-Control", "no-store");
    return welcome;
  }
  return same(request.cookies.get(COOKIE)?.value ?? "", pass) ? NextResponse.next() : notFound();
}

const notFound = () => new NextResponse("Not found", { status: 404 });

const hash = (text: string) => createHash("sha256").update(text).digest("hex");

function same(a: string, b: string): boolean {
  const [left, right] = [Buffer.from(a), Buffer.from(b)];
  return left.length === right.length && timingSafeEqual(left, right);
}
