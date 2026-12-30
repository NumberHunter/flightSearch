"use client";

import { useId, useState } from "react";
import { findErrors, type FormErrors, type SearchForm, type Tab, TABS } from "@/lib/search";
import { DateFields } from "./date-fields";
import { PlacePicker } from "./place-picker";

const TAB_NAMES: Record<Tab, string> = {
  exact: "Exact dates",
  flexible: "Flexible dates",
  be_there_on: "Be there on",
};

type NumberField = "minNights" | "maxNights" | "minWait" | "maxWait";
type DateName = "depart" | "until" | "returnOn" | "returnFrom" | "returnUntil" | "beThere";

interface Props {
  initial: SearchForm;
  showErrors: boolean;
  searching: boolean;
  onSubmit: (form: SearchForm) => void;
}

export function SearchFormFields({ initial, showErrors, searching, onSubmit }: Props) {
  const [form, setForm] = useState(initial);
  const [submitted, setSubmitted] = useState(showErrors);
  const errors: FormErrors = submitted ? findErrors(form) : {};
  const change = (values: Partial<SearchForm>) => setForm((now) => ({ ...now, ...values }));

  function submit(event: React.SyntheticEvent) {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(findErrors(form)).length === 0) onSubmit(form);
  }

  const input = (name: NumberField, label: string, placeholder?: string) => (
    <Field
      label={label}
      value={form[name]}
      error={errors[name]}
      placeholder={placeholder}
      onChange={(value) => change({ [name]: value })}
    />
  );
  const date = (name: DateName, label: string) => ({
    label,
    value: form[name],
    error: errors[name],
  });
  const nights = (
    <>
      {input("minNights", "Min nights")}
      {input("maxNights", "Max nights")}
    </>
  );

  return (
    <form onSubmit={submit} noValidate className="rounded-xl border border-line bg-card p-5">
      <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="Kind of search">
        {TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            aria-pressed={form.tab === tab}
            onClick={() => change({ tab })}
            className={`button ${form.tab === tab ? "border-ink bg-ink text-card hover:bg-ink" : ""}`}
          >
            {TAB_NAMES[tab]}
          </button>
        ))}
      </div>

      <div className="mb-4 grid gap-4 sm:grid-cols-2">
        <PlacePicker
          label="From"
          value={form.from}
          error={errors.from}
          onChange={(from) => change({ from })}
        />
        <PlacePicker
          label="To"
          value={form.to}
          error={errors.to}
          onChange={(to) => change({ to })}
        />
      </div>

      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        {form.tab === "exact" && (
          <DateFields
            key="exact"
            start={date("depart", "Leave on")}
            end={date("returnOn", "Return on (optional)")}
            clear={{ label: "No return", both: false }}
            onChange={({ start, end }) => change({ depart: start, returnOn: end })}
          />
        )}
        {form.tab === "flexible" && (
          <>
            <DateFields
              key="flexible"
              start={date("depart", "Leave from")}
              end={date("until", "Leave until")}
              onChange={({ start, end }) => change({ depart: start, until: end })}
            />
            {!form.oneWay && (
              <>
                <DateFields
                  key="return"
                  start={{ ...date("returnFrom", "Return from (optional)"), placeholder: "Any day" }}
                  end={{ ...date("returnUntil", "Return until (optional)"), placeholder: "Any day" }}
                  clear={{ label: "Any day", both: true }}
                  earliest={form.depart}
                  align="right"
                  onChange={({ start, end }) => change({ returnFrom: start, returnUntil: end })}
                />
                {input("minNights", "Min nights (optional)", "Any")}
                {input("maxNights", "Max nights (optional)", "Any")}
                <p className="col-span-2 text-sm text-muted sm:pt-8">
                  Enter return dates, nights or both.
                </p>
              </>
            )}
          </>
        )}
        {form.tab === "be_there_on" && (
          <>
            <DateFields
              key="be_there_on"
              start={date("beThere", "Be there all day on")}
              onChange={({ start }) => change({ beThere: start })}
            />
            {nights}
          </>
        )}
      </div>

      {form.stops && (
        <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
          {input("minWait", "Shortest wait (hours)")}
          {input("maxWait", "Longest wait (hours)")}
          <div className="col-span-2 sm:pt-8">
            <Checkbox
              label="No overnight connections"
              checked={!form.overnight}
              onChange={(none) => change({ overnight: !none })}
            />
          </div>
        </div>
      )}

      <div className="mt-5 flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          {form.tab === "flexible" && (
            <Checkbox
              label="One way"
              checked={form.oneWay}
              onChange={(oneWay) => change({ oneWay })}
            />
          )}
          <Checkbox
            label="Up to 1 stop (slower)"
            checked={form.stops}
            onChange={(stops) => change({ stops })}
          />
          <Checkbox
            label="Allow returning from or to a different airport"
            checked={!form.sameAirports}
            onChange={(allowed) => change({ sameAirports: !allowed })}
          />
        </div>
        <button
          type="submit"
          disabled={searching}
          className="button border-ink bg-ink px-5 py-2 text-card hover:bg-ink disabled:opacity-60"
        >
          {searching ? "Searching…" : "Search"}
        </button>
      </div>
    </form>
  );
}

interface FieldProps {
  label: string;
  value: string;
  error: string | undefined;
  placeholder: string | undefined;
  onChange: (value: string) => void;
}

function Field({ label, value, error, placeholder, onChange }: FieldProps) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm text-muted">
        {label}
      </label>
      <input
        id={id}
        type="number"
        min={0}
        step="any"
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={error !== undefined}
        aria-describedby={`${id}-error`}
        className="field"
      />
      <p id={`${id}-error`} aria-live="polite" className="mt-1 text-sm text-bad empty:hidden">
        {error}
      </p>
    </div>
  );
}

interface CheckboxProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}

function Checkbox({ label, checked, onChange }: CheckboxProps) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-sm">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="size-4 accent-accent"
      />
      {label}
    </label>
  );
}
