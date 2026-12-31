(function () {
  "use strict";

  var stream = document.getElementById("edition-stream");
  if (!stream) return;

  var STORAGE_KEY = "pharma_favorites_v2";
  var cards = Array.prototype.slice.call(stream.querySelectorAll(".story-card"));
  var sections = Array.prototype.slice.call(stream.querySelectorAll(".stream-section"));
  var currentKeys = new Set(cards.map(function (card) { return card.dataset.key; }));
  var favorites = readFavorites();
  var state = { query: "", favoritesOnly: false };

  var search = document.getElementById("search-input");
  var clear = document.getElementById("search-clear");
  var favFilter = document.getElementById("favorite-filter");
  var favCount = document.getElementById("favorite-count");
  var status = document.getElementById("stream-status");
  var empty = document.getElementById("empty-state");
  var emptyTitle = document.getElementById("empty-title");
  var emptyCopy = document.getElementById("empty-copy");

  function readFavorites() {
    try {
      var parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "[]");
      return new Set(Array.isArray(parsed) ? parsed.filter(function (value) { return typeof value === "string"; }) : []);
    } catch (error) {
      return new Set();
    }
  }

  function persistFavorites() {
    try { window.localStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(favorites))); } catch (error) { /* 本地存储不可用时仅保留当前页面状态 */ }
  }

  function countCurrentFavorites() {
    var count = 0;
    currentKeys.forEach(function (key) { if (favorites.has(key)) count++; });
    return count;
  }

  function paintFavorite(button, on) {
    var title = button.closest(".story-card").querySelector(".story-title").textContent;
    button.setAttribute("aria-pressed", String(on));
    button.setAttribute("aria-label", (on ? "取消收藏：" : "收藏：") + title);
    button.querySelector(".fav-label").textContent = on ? "已收藏" : "收藏";
  }

  function applyFilters() {
    var query = state.query.trim().toLowerCase();
    var visible = 0;
    cards.forEach(function (card) {
      var haystack = card.textContent.toLowerCase();
      var matchesQuery = !query || haystack.indexOf(query) !== -1;
      var matchesFavorite = !state.favoritesOnly || favorites.has(card.dataset.key);
      var show = matchesQuery && matchesFavorite;
      card.hidden = !show;
      if (show) visible++;
    });
    sections.forEach(function (section) {
      section.hidden = !Array.prototype.some.call(section.querySelectorAll(".story-card"), function (card) { return !card.hidden; });
    });

    var favTotal = countCurrentFavorites();
    if (clear) clear.hidden = !state.query;
    if (favCount) favCount.textContent = String(favTotal);
    if (favFilter) favFilter.setAttribute("aria-pressed", String(state.favoritesOnly));

    var parts = [];
    if (state.query.trim()) parts.push("“" + state.query.trim() + "”");
    if (state.favoritesOnly) parts.push("只看收藏");
    if (status) {
      if (parts.length) status.textContent = parts.join(" · ") + " · 显示 " + visible + " 条";
      else status.textContent = "共 " + cards.length + " 条，按主题编排";
    }

    if (empty) {
      var none = visible === 0;
      empty.classList.toggle("is-visible", none);
      if (none) {
        if (state.favoritesOnly && favTotal === 0) {
          emptyTitle.textContent = "还没有收藏";
          emptyCopy.textContent = "点击文章右下角的收藏按钮，即可把想回看的内容留在本浏览器中。";
        } else if (state.favoritesOnly) {
          emptyTitle.textContent = "收藏夹中没有匹配内容";
          emptyCopy.textContent = "可以清空搜索词，或取消“只看收藏”查看全部条目。";
        } else {
          emptyTitle.textContent = "没有找到匹配内容";
          emptyCopy.textContent = "试试更短的公司名、药品名或治疗领域关键词。";
        }
      }
    }
  }

  if (search) {
    search.addEventListener("input", function () { state.query = search.value; applyFilters(); });
    search.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && search.value) { search.value = ""; state.query = ""; applyFilters(); }
    });
  }
  if (clear) clear.addEventListener("click", function () { if (search) { search.value = ""; search.focus(); } state.query = ""; applyFilters(); });
  if (favFilter) favFilter.addEventListener("click", function () { state.favoritesOnly = !state.favoritesOnly; applyFilters(); });

  stream.addEventListener("click", function (event) {
    var button = event.target.closest(".fav-btn");
    if (!button) return;
    var key = button.closest(".story-card").dataset.key;
    var on;
    if (favorites.has(key)) { favorites.delete(key); on = false; }
    else { favorites.add(key); on = true; }
    persistFavorites();
    paintFavorite(button, on);
    applyFilters();
  });

  cards.forEach(function (card) {
    var button = card.querySelector(".fav-btn");
    if (button) paintFavorite(button, favorites.has(card.dataset.key));
  });
  applyFilters();
})();
