const countrySearch = document.querySelector("#country-search");
const countryRows = [...document.querySelectorAll("#country-list tr")];
countrySearch.addEventListener("input", () => {
  const query = countrySearch.value.trim().toLocaleLowerCase();
  for (const row of countryRows) row.hidden = !row.dataset.search.toLocaleLowerCase().includes(query);
});
