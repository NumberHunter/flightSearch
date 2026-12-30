/** The search form's values, kept in the page's address, and the API request they make. */

import { addDays } from "date-fns";
import type { SearchRequest } from "./api";
import { toDate, toDay } from "./dates";

export const TABS = ["exact", "flexible", "be_there_on"] as const;
export type Tab = (typeof TABS)[number];

/** Tabs share fields, so switching between them keeps what was typed. */
export interface SearchForm {
  tab: Tab;
  from: string[];
  to: string[];
  depart: string; // the day, or the first day of a range
  until: string; // the last day of a range
  returnOn: string;
  returnFrom: string; // flexible dates only; both or neither
  returnUntil: string;
  beThere: string;
  minNights: string; // with return dates, both can be left empty
  maxNights: string;
  oneWay: boolean; // flexible dates only
  sameAirports: boolean;
  stops: boolean; // up to 1 stop each way; the next three only matter with it
  minWait: string; // hours
  maxWait: string;
  overnight: boolean;
}

export type FormErrors = Partial<Record<keyof SearchForm, string>>;

export const EMPTY_FORM: SearchForm = {
  tab: "flexible",
  from: [],
  to: [],
  depart: "",
  until: "",
  returnOn: "",
  returnFrom: "",
  returnUntil: "",
  beThere: "",
  minNights: "3",
  maxNights: "7",
  oneWay: false,
  sameAirports: false,
  stops: false,
  minWait: "2",
  maxWait: "24",
  overnight: true,
};

/** Only what the chosen tab uses, so the address stays short. */
export function toParams(form: SearchForm): URLSearchParams {
  const params = new URLSearchParams({
    type: form.tab,
    from: form.from.join(","),
    to: form.to.join(","),
  });
  if (form.tab === "be_there_on") {
    params.set("date", form.beThere);
  } else {
    params.set("depart", form.depart);
  }
  if (form.tab === "exact" && form.returnOn) params.set("return", form.returnOn);
  if (form.tab === "flexible") params.set("until", form.until);
  if (usesReturnDates(form)) {
    params.set("backFrom", form.returnFrom);
    params.set("backUntil", form.returnUntil);
  }
  if (usesNights(form)) {
    params.set("min", form.minNights);
    params.set("max", form.maxNights);
  }
  if (form.sameAirports) params.set("same", "1");
  if (form.stops) {
    params.set("stops", "1");
    params.set("wait", `${form.minWait}-${form.maxWait}`);
    if (!form.overnight) params.set("overnight", "0");
  }
  return params;
}

/** The form for an address, or null if the address has no search in it. */
export function fromParams(params: URLSearchParams): SearchForm | null {
  const tab = TABS.find((name) => name === params.get("type"));
  if (tab === undefined) return null;
  const text = (name: string) => params.get(name) ?? "";
  const list = (name: string) => text(name).split(",").filter(Boolean);
  // Return dates without nights: the nights were left empty.
  const defaults = params.has("backFrom") ? { minNights: "", maxNights: "" } : EMPTY_FORM;
  const [minWait, maxWait] = text("wait").split("-");
  return {
    tab,
    from: list("from"),
    to: list("to"),
    depart: text("depart"),
    until: text("until"),
    returnOn: text("return"),
    returnFrom: text("backFrom"),
    returnUntil: text("backUntil"),
    beThere: text("date"),
    minNights: params.get("min") ?? defaults.minNights,
    maxNights: params.get("max") ?? defaults.maxNights,
    oneWay: tab === "flexible" && !params.has("min") && !params.has("backFrom"),
    sameAirports: params.get("same") === "1",
    stops: params.get("stops") === "1",
    minWait: minWait || EMPTY_FORM.minWait,
    maxWait: maxWait || EMPTY_FORM.maxWait,
    overnight: params.get("overnight") !== "0",
  };
}

/** What's missing or impossible. The API checks everything else, such as past dates. */
export function findErrors(form: SearchForm): FormErrors {
  const errors: FormErrors = {};
  if (form.from.length === 0) errors.from = "Add at least one place";
  if (form.to.length === 0) errors.to = "Add at least one place";
  if (form.tab === "be_there_on") {
    if (!form.beThere) errors.beThere = "Choose a day";
  } else if (!form.depart) {
    errors.depart = "Choose a day";
  }
  // ISO dates sort as text.
  if (form.tab === "exact" && form.returnOn && form.returnOn < form.depart) {
    errors.returnOn = "This is before you leave";
  }
  if (form.tab === "flexible") {
    if (!form.until) errors.until = "Choose a day";
    else if (form.until < form.depart) errors.until = "This is before the first day";
  }
  if (usesNights(form)) {
    if (!isNights(form.minNights)) errors.minNights = "Enter a number of nights";
    if (!isNights(form.maxNights)) errors.maxNights = "Enter a number of nights";
    else if (Number(form.maxNights) < Number(form.minNights)) {
      errors.maxNights = "This is less than the minimum";
    } else if (form.tab === "be_there_on" && Number(form.maxNights) < 2) {
      errors.maxNights = "A full day there needs at least 2 nights";
    }
  }
  if (form.tab === "flexible" && !form.oneWay) {
    if (!usesNights(form) && !usesReturnDates(form)) {
      errors.minNights = "Enter nights or return dates";
    }
    Object.assign(errors, findReturnErrors(form, errors));
  }
  if (form.stops) {
    if (!isHours(form.minWait) || Number(form.minWait) < 0.5) {
      errors.minWait = "Enter hours, at least 0.5";
    }
    if (!isHours(form.maxWait) || Number(form.maxWait) > 48) {
      errors.maxWait = "Enter hours, at most 48";
    } else if (Number(form.maxWait) <= Number(form.minWait)) {
      errors.maxWait = "This must be more than the shortest";
    }
  }
  return errors;
}

function findReturnErrors(form: SearchForm, others: FormErrors): FormErrors {
  if (!usesReturnDates(form)) return {};
  if (!form.returnFrom) return { returnFrom: "Choose a day" };
  if (!form.returnUntil) return { returnUntil: "Choose a day" };
  if (form.returnUntil < form.returnFrom) {
    return { returnUntil: "This is before the first day" };
  }
  if (Object.keys(others).some((name) => FLEXIBLE_FIELDS.includes(name))) return {};
  if (form.returnUntil < form.depart) return { returnUntil: "This is before you leave" };
  if (!usesNights(form)) return {};
  if (form.returnUntil < daysAfter(form.depart, Number(form.minNights))) {
    return { returnUntil: `Too early for a stay of ${form.minNights} nights` };
  }
  // Nights count from landing, which can be the next day, or later with a stop. The API
  // knows exactly how much later.
  const landing = form.stops ? 4 : 1;
  if (form.returnFrom > daysAfter(form.until, landing + Number(form.maxNights))) {
    return { returnFrom: `Too late for a stay of ${form.maxNights} nights` };
  }
  return {};
}

export function toRequest(form: SearchForm): SearchRequest {
  return {
    origin: form.from,
    destination: form.to,
    dates: toDates(form),
    same_airports: form.sameAirports,
    max_stops: form.stops ? 1 : 0,
    ...(form.stops && {
      connection: {
        min_hours: Number(form.minWait),
        max_hours: Number(form.maxWait),
        overnight: form.overnight,
      },
    }),
  };
}

function toDates(form: SearchForm): SearchRequest["dates"] {
  const stay = { min_nights: Number(form.minNights), max_nights: Number(form.maxNights) };
  switch (form.tab) {
    case "exact":
      return { type: "exact", depart: form.depart, return: form.returnOn || null };
    case "flexible":
      return {
        type: "flexible",
        depart: { start: form.depart, end: form.until },
        stay: usesNights(form) ? stay : null,
        return: usesReturnDates(form) ? { start: form.returnFrom, end: form.returnUntil } : null,
      };
    case "be_there_on":
      return { type: "be_there_on", date: form.beThere, stay };
  }
}

const usesNights = (form: SearchForm) =>
  form.tab === "be_there_on" ||
  (form.tab === "flexible" && !form.oneWay && Boolean(form.minNights || form.maxNights));

const usesReturnDates = (form: SearchForm) =>
  form.tab === "flexible" && !form.oneWay && Boolean(form.returnFrom || form.returnUntil);

/** The fields the return dates are compared with. */
const FLEXIBLE_FIELDS = ["depart", "until", "minNights", "maxNights"];

const daysAfter = (day: string, count: number) => toDay(addDays(toDate(day)!, count));

const isHours = (text: string) => /^\d{1,2}(\.\d{1,2})?$/.test(text);
const isNights = (text: string) => /^\d{1,3}$/.test(text);
