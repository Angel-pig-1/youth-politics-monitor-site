const mediaSearch = document.querySelector("#media-search");
const mediaArticles = [...document.querySelectorAll("#media-list > article")];
mediaSearch.addEventListener("input", () => {
  const query = mediaSearch.value.trim().toLocaleLowerCase();
  for (const article of mediaArticles) article.hidden = !article.dataset.search.toLocaleLowerCase().includes(query);
});
