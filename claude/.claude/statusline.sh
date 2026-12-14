#!/bin/sh
# Status line for Claude Code: context usage, plus just enough to say where you are.
# stdin is the status JSON documented at code.claude.com/docs/en/statusline.

input=$(cat)
printf '%s' "$input" | jq -rj '
  def unit:
    if . >= 1000000 then "\(((. / 100000) | round) / 10)M"
    elif . >= 1000 then "\((. / 1000) | round)k"
    else "\(.)" end;

  def dim: "[2m" + . + "[0m";

  # Green under half full, yellow past that, red once compaction is in sight.
  def pct_color: if . < 50 then "32" elif . < 80 then "33" else "31" end;

  (.workspace.current_dir | sub("^" + env.HOME; "~")) as $dir
  | .context_window as $c
  | ($dir | dim) + "  " + (.model.display_name | dim) + "  "
  + (if $c.used_percentage == null then ("ctx --" | dim)
     else "[\($c.used_percentage | pct_color)mctx \($c.used_percentage | round)%[0m"
          + " " + ("\($c.total_input_tokens | unit)/\($c.context_window_size | unit)" | dim)
     end)
'

# Side effects for moonlight: usage limits and per-session context, written
# atomically. A failure here must never blank the line, hence the guard.
{
  dir=${MOONLIGHT_CACHE_DIR:-$HOME/.cache/claude}
  old=$(cat "$dir/usage.json" 2>/dev/null)
  printf '%s' "$input" | jq -cr --arg old "$old" '
    # Keep the newer reading per window: an idle session re-renders old numbers.
    def win($new; $old):
      if $new == null then $old
      elif $old == null then $new
      elif $new.resets_at > $old.resets_at then $new
      elif $new.resets_at == $old.resets_at and $new.used_percentage >= $old.used_percentage then $new
      else $old end;
    (now | floor) as $t
    | (try ($old | fromjson | select(type == "object")) catch null // {}) as $o
    | (.rate_limits // {}) as $r
    | (if ($r.five_hour != null or $r.seven_day != null) then
         ({five_hour: win($r.five_hour; $o.five_hour),
           seven_day: win($r.seven_day; $o.seven_day)}) as $m
         | if (($r.five_hour != null and $m.five_hour == $r.five_hour)
             or ($r.seven_day != null and $m.seven_day == $r.seven_day)) then
             "usage.json\t" + ($m + {observed_at: $t} | with_entries(select(.value != null)) | tojson)
           else empty end
       else empty end),
      (if (.session_id // "" | test("^[A-Za-z0-9_-]+$"))
          and .context_window.used_percentage != null then
         "sessions/\(.session_id).json\t"
         + ({used_percentage: .context_window.used_percentage, observed_at: $t} | with_entries(select(.value != null)) | tojson)
       else empty end)
  ' | while IFS="$(printf '\t')" read -r rel body; do
    mkdir -p "$(dirname "$dir/$rel")" || continue
    printf '%s\n' "$body" > "$dir/$rel.tmp.$$" && mv "$dir/$rel.tmp.$$" "$dir/$rel"
  done
} 2>/dev/null || true
