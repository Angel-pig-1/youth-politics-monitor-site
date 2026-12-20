// 滚动渐显：仅增强，失败时内容保持可见
(function () {
  if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  var targets = document.querySelectorAll(".panel,.stat-strip,.feature-split,.mission-section,.organization-card,.risk-card,.candidate-event-list article,.movement-list article,.hero-index");
  if (!targets.length) return;
  var io = new IntersectionObserver(function (entries) {
    for (var i = 0; i < entries.length; i++) {
      if (entries[i].isIntersecting) {
        entries[i].target.classList.add("rise");
        io.unobserve(entries[i].target);
      }
    }
  }, {rootMargin: "0px 0px -6% 0px"});
  for (var j = 0; j < targets.length; j++) io.observe(targets[j]);
})();
