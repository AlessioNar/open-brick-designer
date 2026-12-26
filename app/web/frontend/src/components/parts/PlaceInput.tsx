import { useState } from "react";
import { inventoryApi } from "../../api";

/** Where a set or a parts list is kept (a house, a room). Saved on Enter or when leaving the field; `places` are suggested. */
export default function PlaceInput({ id, name, place, places, onSaved, onError }:
  { id: string; name: string; place: string; places: string[]; onSaved: () => void; onError: (message: string) => void }) {
  const [text, setText] = useState(place);
  async function save() {
    if (text.trim() === place) return;
    try { await inventoryApi.setPlace(id, text.trim()); onSaved(); } catch (e) { setText(place); onError((e as Error).message); }
  }
  return <label className="place-input small"><span className="muted">Place</span>
    <input value={text} maxLength={80} placeholder="Where is it?" aria-label={`Place of ${name}`} list={`places-${id}`}
      onChange={e => setText(e.target.value)} onBlur={() => void save()} onKeyDown={e => e.key === "Enter" && e.currentTarget.blur()} />
    <datalist id={`places-${id}`}>{places.map(p => <option key={p} value={p} />)}</datalist>
  </label>;
}
