## 2027-01-01: the standards check reads a recipe in backticks

- **Fixed:** evidence that starts with a `just` recipe in backticks was called a false claim, twice in the gitea project. It is accepted now when the recipe exists, also with `;`, `,` or `:` after the name. The message about missing evidence is cut to one line.
