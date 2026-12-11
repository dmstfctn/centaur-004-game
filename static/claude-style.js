// "AI Style": an optional theme for the player pages (see claude-style.css). Load in <head>, after the stylesheets:
// it applies the saved choice before the page is drawn (so there's no flash of the plain look), then adds the toggle
// fixed in the bottom left. Off by default; the choice is kept in this browser's localStorage.
(() => {
  const KEY = "claudeStyle";
  const root = document.documentElement;
  let on = false;
  try { on = localStorage.getItem(KEY) === "on"; } catch (e) { /* storage blocked: stay off */ }
  root.classList.toggle("claude", on);

  function addToggle() {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "claude-toggle";
    // The button names, and looks like, the style it switches to: "AI Style" in the AI look, "HTML Style" in black
    // and white
    const label = () => {
      b.textContent = on ? "HTML Style" : "AI Style";
      b.title = on ? "Back to the plain look" : "Switch to the AI look";
    };
    label();
    b.addEventListener("click", () => {
      on = !on;
      root.classList.toggle("claude", on);
      label();
      try { localStorage.setItem(KEY, on ? "on" : "off"); } catch (e) { /* not kept: fine */ }
      // Type and padding change heights: let pages that place things by measuring (the play page's contents) redo it
      dispatchEvent(new Event("resize"));
    });
    document.body.append(b);
    document.body.classList.add("has-claude-toggle");
  }

  if (document.body) addToggle();
  else document.addEventListener("DOMContentLoaded", addToggle);
})();
