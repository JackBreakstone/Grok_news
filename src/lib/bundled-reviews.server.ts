// Baked into the published server at build time. The live sandbox still reads
// news_agent/reviews from disk; this copy is what the public link can see.
export const bundledReviews = import.meta.glob("../../news_agent/reviews/*.md", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;
