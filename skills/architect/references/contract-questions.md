# Contract questions

Ask these of every interface and answer the ones that can happen. Grouped
from 143 contract findings in this pipeline's past reviews, most frequent
first. An answer is a row in the interface's condition table.

1. Which forms count, and which look-alikes do not? (quoted, commented,
   fenced, empty, variant spellings, other encodings)
2. What enforces this promise, and who can get around it?
3. What if it runs twice, concurrently, out of order, or over existing state?
4. What happens on a wrong type, a bad value, or a failed read or write?
5. Where does text you did not write end up (shell, path, prompt, page)?
6. Can the caller tell empty or partial from clean?
7. Which repository, machine or install does this assume?
8. How large can the input get, and what does it cost then?
9. If it stops midway, what is left and who notices?
