/* The chat, made quicker. The page works without this file: the composer is a
   normal form and every quick reply is a normal submit button, so a message
   posts and the page reloads. With JavaScript the same request is sent in the
   background and the server's HTML for the new messages is appended, so the
   thread does not jump and the box keeps focus.

   The server is the only thing that writes a message. Nothing here composes
   text, decides an action or touches the conversation state. */
(function () {
  "use strict";

  var form = document.getElementById("chat-compose");
  var input = document.getElementById("chat-input");
  var thread = document.getElementById("chat-thread");
  var scroll = document.getElementById("chat-scroll");
  var anchor = document.getElementById("latest");
  if (!form || !input || !thread || !scroll) return;

  var sending = false;

  function toBottom(smooth) {
    scroll.scrollTo({ top: scroll.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }

  function grow() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 132) + "px";
  }

  function append(html) {
    var holder = document.createElement("div");
    holder.innerHTML = html;
    while (holder.firstChild) {
      thread.insertBefore(holder.firstChild, anchor);
    }
  }

  function thinking(on) {
    var existing = document.getElementById("thinking");
    if (!on) {
      if (existing) existing.remove();
      return;
    }
    if (existing) return;
    var bubble = document.createElement("div");
    bubble.id = "thinking";
    bubble.className = "msg msg-agent";
    bubble.innerHTML = '<div class="bubble"><p class="msg-text">' +
      '<span class="dot"></span><span class="dot"></span><span class="dot"></span></p></div>';
    thread.insertBefore(bubble, anchor);
    toBottom(true);
  }

  function setBusy(on) {
    sending = on;
    input.disabled = on;
    var button = form.querySelector("button[type=submit]");
    if (button) button.disabled = on;
    document.querySelectorAll(".chip-say").forEach(function (chip) {
      chip.disabled = on;
    });
  }

  function send(text) {
    if (sending || !text || !text.trim()) return;
    setBusy(true);
    thinking(true);

    fetch(form.action, {
      method: "POST",
      headers: { "Accept": "application/json", "Content-Type": "application/json" },
      body: JSON.stringify({ message: text })
    })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        thinking(false);
        (data.messages || []).forEach(function (message) {
          append(message.html);
        });
        input.value = "";
        grow();
        setBusy(false);
        input.focus();
        toBottom(true);
      })
      .catch(function () {
        // Anything unexpected: let the browser do the plain form post.
        thinking(false);
        setBusy(false);
        var field = document.createElement("input");
        field.type = "hidden";
        field.name = "message";
        field.value = text;
        form.appendChild(field);
        form.submit();
      });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    send(input.value);
  });

  input.addEventListener("input", grow);
  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send(input.value);
    }
  });

  // Quick replies are submit buttons in their own little form.
  document.addEventListener("click", function (event) {
    var chip = event.target.closest ? event.target.closest(".chip-say") : null;
    if (!chip) return;
    event.preventDefault();
    send(chip.value || chip.textContent);
  });

  // Pictures and fonts arrive after the first paint and make the thread taller.
  // Stay pinned to the bottom while the reader has not scrolled up.
  var pinned = true;
  scroll.addEventListener("scroll", function () {
    pinned = scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 48;
  });
  if (window.ResizeObserver) {
    new ResizeObserver(function () { if (pinned) toBottom(false); }).observe(thread);
  }

  grow();
  input.focus();
  toBottom(false);
  window.addEventListener("load", function () { toBottom(false); });
  window.setTimeout(function () { toBottom(false); }, 400);
})();
