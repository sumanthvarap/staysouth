/* Small progressive enhancement layer: the pages work without this file,
   this just makes the dates, availability, price and forecast update as you
   type instead of on submit. */
(function () {
  "use strict";

  var DAY = 24 * 60 * 60 * 1000;

  function isoDate(date) {
    return date.toISOString().slice(0, 10);
  }

  function addDays(value, days) {
    var date = new Date(value + "T00:00:00");
    return isoDate(new Date(date.getTime() + days * DAY));
  }

  function rupees(amount) {
    var digits = String(Math.abs(Math.round(amount)));
    if (digits.length > 3) {
      var head = digits.slice(0, -3);
      var tail = digits.slice(-3);
      var parts = [];
      while (head.length > 2) {
        parts.unshift(head.slice(-2));
        head = head.slice(0, -2);
      }
      if (head) parts.unshift(head);
      digits = parts.join(",") + "," + tail;
    }
    return "\u20b9" + digits;
  }

  // Date inputs cannot be set in the past, and check-out follows check-in.
  var today = isoDate(new Date());
  document.querySelectorAll("[data-date-start]").forEach(function (el) {
    el.min = today;
    el.addEventListener("change", function () {
      var out = document.querySelector("[data-date-end]");
      if (out && (!out.value || out.value <= el.value)) {
        out.value = addDays(el.value, 1);
        out.dispatchEvent(new Event("change"));
      }
    });
  });
  document.querySelectorAll("[data-date-end]").forEach(function (el) {
    el.min = addDays(today, 1);
  });

  // Place suggestions from /api/places (OpenStreetMap). Fails quietly.
  var placeInput = document.getElementById("place");
  var list = document.getElementById("place-suggestions");
  if (placeInput && list) {
    var timer = null;
    placeInput.addEventListener("input", function () {
      var query = placeInput.value.trim();
      clearTimeout(timer);
      if (query.length < 3) return;
      timer = setTimeout(function () {
        fetch("/api/places?q=" + encodeURIComponent(query))
          .then(function (res) { return res.json(); })
          .then(function (data) {
            list.innerHTML = "";
            (data.results || []).forEach(function (place) {
              var option = document.createElement("option");
              option.value = place.name;
              option.label = [place.state, place.name].filter(Boolean).join(" · ");
              list.appendChild(option);
            });
          })
          .catch(function () { /* no suggestions is fine */ });
      }, 400);
    });
  }

  // ------------------------------------------------------- booking widget
  var form = document.getElementById("booking-form");
  if (!form) return;

  var price = parseInt(form.dataset.price, 10);
  var totalRooms = parseInt(form.dataset.rooms, 10);
  var checkIn = form.querySelector("[name=check_in]");
  var checkOut = form.querySelector("[name=check_out]");
  var guests = form.querySelector("[name=guests]");
  var rooms = form.querySelector("[name=rooms]");
  var availability = document.getElementById("availability");
  var estimate = document.getElementById("estimate");
  var factsFree = document.getElementById("facts-free");
  var button = document.getElementById("book-button");
  var forecastBox = document.getElementById("forecast");

  function showAvailability(text, free) {
    if (!availability) return;
    availability.classList.toggle("is-out", free === 0);
    var span = availability.querySelector(".avail-text");
    if (span) span.textContent = text;
  }

  function renderEstimate(nights) {
    if (!estimate) return;
    var subtotal = price * nights * parseInt(rooms.value || "1", 10);
    var total = subtotal + Math.round(subtotal * 0.02);
    var row = estimate.querySelector(".estimate-row");
    if (row) {
      row.innerHTML = "<span>" + nights + " night" + (nights === 1 ? "" : "s") +
        " · " + rooms.value + " room" + (rooms.value === "1" ? "" : "s") +
        "</span><strong>" + rupees(total) + "</strong>";
    }
  }

  function refreshAvailability() {
    if (!checkIn.value || !checkOut.value || checkOut.value <= checkIn.value) {
      showAvailability("Pick your dates to see what is free.", 1);
      return;
    }
    var url = "/api/availability?property=" + encodeURIComponent(form.dataset.slug || "") +
      "&check_in=" + checkIn.value + "&check_out=" + checkOut.value +
      "&rooms=" + rooms.value;
    fetch(url)
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (data.error) {
          showAvailability(data.error, 1);
          return;
        }
        if (factsFree) factsFree.textContent = data.rooms_free;
        renderEstimate(data.nights);
        if (data.available) {
          showAvailability(data.rooms_free + " of " + data.rooms_total +
            " rooms free for these dates", data.rooms_free);
          if (button) button.disabled = false;
        } else {
          showAvailability("No rooms left for these dates", 0);
          if (button) button.disabled = true;
        }
      })
      .catch(function () { /* leave the server-rendered text in place */ });
  }

  function refreshForecast() {
    if (!forecastBox || !checkIn.value || !checkOut.value) return;
    var slug = forecastBox.dataset.slug;
    fetch("/api/weather?property=" + encodeURIComponent(slug) +
      "&check_in=" + checkIn.value + "&check_out=" + checkOut.value)
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (!data.available) {
          forecastBox.innerHTML = '<p class="muted">' + (data.reason || "No forecast available.") + "</p>";
          return;
        }
        var html = '<div class="forecast">';
        data.days.forEach(function (day) {
          html += '<div class="forecast-day">' +
            '<span class="forecast-date">' + day.date.slice(8) + "/" + day.date.slice(5, 7) + "</span>" +
            '<span class="forecast-dot icon-' + day.icon + '"></span>' +
            '<span class="forecast-temp">' + day.max + "\u00b0 <small>" + day.min + "\u00b0</small></span>" +
            '<span class="forecast-label">' + day.label +
            (day.rain_mm ? " \u00b7 " + day.rain_mm + " mm" : "") + "</span></div>";
        });
        html += "</div>";
        forecastBox.innerHTML = html;
      })
      .catch(function () { /* keep what the server rendered */ });
  }

  form.dataset.slug = form.dataset.slug || (form.getAttribute("action") || "").split("/")[2] || "";

  [checkIn, checkOut, rooms, guests].forEach(function (el) {
    if (!el) return;
    el.addEventListener("change", function () {
      refreshAvailability();
      refreshForecast();
    });
  });

  refreshAvailability();
})();
