"use client";

import { useId, useState } from "react";
import {
  NEARBY_KM,
  placeLabel,
  splitPlace,
  type Suggestion,
  suggestPlaces,
  withDistance,
} from "@/lib/places";
import { usePlaces } from "@/lib/use-places";

interface Props {
  label: string;
  value: string[];
  error: string | undefined;
  onChange: (value: string[]) => void;
}

/** Several places, each picked from suggestions. Keyboard: arrows, Enter, Escape, Backspace. */
export function PlacePicker({ label, value, error, onChange }: Props) {
  const id = useId();
  const { places, byCode, error: loadError } = usePlaces();
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const suggestions = suggestPlaces(places, text);
  const open = text.trim() !== "";
  const message = loadError?.message ?? error;

  function type(next: string) {
    setText(next);
    setActive(0);
  }

  function add(suggestion: Suggestion) {
    const { code } = splitPlace(suggestion.value);
    // Picking "and nearby" for a chosen airport changes it instead of adding it twice.
    onChange([...value.filter((place) => splitPlace(place).code !== code), suggestion.value]);
    type("");
  }

  function keyDown(event: React.KeyboardEvent) {
    if (event.key === "Backspace" && text === "") {
      onChange(value.slice(0, -1));
    } else if (event.key === "Escape") {
      type("");
    } else if (open && event.key === "Enter") {
      event.preventDefault(); // pick, don't search yet
      if (suggestions[active]) add(suggestions[active]);
    } else if (open && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : suggestions.length - 1;
      setActive((now) => (now + step) % Math.max(suggestions.length, 1));
    }
  }

  /** Text left behind isn't a place, so it goes, unless it's exactly a code. */
  function blur() {
    const typed = byCode.get(text.trim().toUpperCase());
    if (typed) add({ value: typed.code, label: "", hint: "" });
    else type("");
  }

  return (
    <div className="relative">
      <label htmlFor={id} className="mb-1 block text-sm text-muted">
        {label}
      </label>
      <div className="flex min-h-10 flex-wrap items-center gap-1.5 rounded-lg border border-line bg-card p-1.5">
        {value.map((place) => (
          <Chip
            key={place}
            place={place}
            label={placeLabel(splitPlace(place).code, byCode)}
            isAirport={byCode.get(splitPlace(place).code)?.type === "airport"}
            onChange={(next) => onChange(value.map((old) => (old === place ? next : old)))}
            onRemove={() => onChange(value.filter((old) => old !== place))}
          />
        ))}
        <input
          id={id}
          role="combobox"
          aria-expanded={open}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={open && suggestions[active] ? `${id}-${active}` : undefined}
          aria-invalid={message !== undefined}
          aria-describedby={`${id}-error`}
          autoComplete="off"
          placeholder={value.length === 0 ? "City, airport or code" : "Add a place"}
          value={text}
          onChange={(event) => type(event.target.value)}
          onKeyDown={keyDown}
          onBlur={blur}
          className="h-7 min-w-24 flex-1 bg-transparent px-1 text-sm outline-none"
        />
      </div>
      <ul
        id={`${id}-list`}
        role="listbox"
        aria-label={`Places for ${label}`}
        hidden={!open}
        className="absolute inset-x-0 z-10 mt-1 rounded-lg border border-line bg-card p-1 shadow-lg"
      >
        {suggestions.map((suggestion, index) => (
          <li
            key={suggestion.value}
            id={`${id}-${index}`}
            role="option"
            aria-selected={index === active}
            onMouseEnter={() => setActive(index)}
            // Before the input loses focus, which would close the list.
            onMouseDown={(event) => {
              event.preventDefault();
              add(suggestion);
            }}
            className={`flex cursor-pointer justify-between gap-3 rounded-md px-2 py-1.5 text-sm ${
              index === active ? "bg-hover" : ""
            }`}
          >
            <span className="min-w-0 truncate">{suggestion.label}</span>
            <span className="shrink-0 text-muted">{suggestion.hint}</span>
          </li>
        ))}
        {suggestions.length === 0 && (
          <li className="px-2 py-1.5 text-sm text-muted">
            {places.length === 0 ? "Loading places…" : "No matching places"}
          </li>
        )}
      </ul>
      <p id={`${id}-error`} aria-live="polite" className="mt-1 text-sm text-bad empty:hidden">
        {message}
      </p>
    </div>
  );
}

interface ChipProps {
  place: string;
  label: string;
  isAirport: boolean;
  onChange: (place: string) => void;
  onRemove: () => void;
}

function Chip({ place, label, isAirport, onChange, onRemove }: ChipProps) {
  const { code, km } = splitPlace(place);
  // Keep a distance from the address that isn't one of the usual ones.
  const distances = km === null || NEARBY_KM.includes(km) ? NEARBY_KM : [...NEARBY_KM, km];
  return (
    <span className="inline-flex items-center gap-1 rounded-md bg-accent-soft px-2 py-0.5 text-sm text-accent">
      {label}
      {isAirport && (
        <select
          aria-label={`Airports near ${label}`}
          value={km ?? ""}
          onChange={(event) =>
            onChange(withDistance(code, event.target.value ? Number(event.target.value) : null))
          }
          className="cursor-pointer rounded bg-accent-soft text-xs"
        >
          <option value="">only</option>
          {distances.map((distance) => (
            <option key={distance} value={distance}>
              + {distance} km
            </option>
          ))}
        </select>
      )}
      <button
        type="button"
        onClick={onRemove}
        aria-label={`Remove ${label}`}
        className="cursor-pointer px-1"
      >
        ×
      </button>
    </span>
  );
}
