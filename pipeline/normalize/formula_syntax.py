from __future__ import annotations

import re
from collections import Counter


ENVIRONMENT_TOKEN = re.compile(r"\\(begin|end)\{([A-Za-z*]+)\}")


def repair_formula_syntax(latex: str) -> tuple[str, list[str]]:
    """Repair delimiter-only LaTeX defects without inventing math content."""
    repaired = latex
    transforms: list[str] = []
    leading_display = re.match(r"^\s*\\\[\s*", repaired)
    trailing_display = re.search(r"\s*\\\]\s*$", repaired)
    if leading_display is not None or trailing_display is not None:
        if leading_display is not None:
            repaired = repaired[leading_display.end() :]
        trailing_display = re.search(r"\s*\\\]\s*$", repaired)
        if trailing_display is not None:
            repaired = repaired[: trailing_display.start()]
        repaired = repaired.strip()
        transforms.append("unwrap-nested-display-delimiters")
    text_underscore_repairs = 0

    def escape_text_underscores(match: re.Match[str]) -> str:
        nonlocal text_underscore_repairs
        content = match.group(1)
        escaped, count = re.subn(r"(?<!\\)_", r"\\_", content)
        text_underscore_repairs += count
        return rf"\text{{{escaped}}}"

    repaired = re.sub(r"\\text\{([^{}]*)\}", escape_text_underscores, repaired)
    if text_underscore_repairs:
        transforms.append("escape-literal-underscores-inside-text")

    # OCR sometimes drops only the outer closing brace from an otherwise
    # balanced ``\\text{...}`` nested in ``\\underline{...}``. Repair this
    # narrow case only when the suffix after the underline opener is balanced;
    # genuinely truncated equations remain review-only.
    underline_prefix = r"\underline{"
    stripped = repaired.lstrip()
    if stripped.startswith(underline_prefix):
        leading_ws = repaired[: len(repaired) - len(stripped)]
        suffix = stripped[len(underline_prefix) :]
        if (
            suffix.startswith(r"\text{")
            and _balanced(suffix, "{", "}")
            and not _balanced(stripped, "{", "}")
        ):
            repaired = leading_ws + stripped + "}"
            transforms.append("close-unambiguous-underline-text-wrapper")

    leading = re.match(r"^(\s*)&(\s*)", repaired)
    if leading is not None:
        repaired = (
            repaired[: leading.start()]
            + leading.group(1)
            + leading.group(2)
            + repaired[leading.end() :]
        )
        transforms.append("remove-leading-alignment-marker-outside-environment")
    repaired, separator_count = re.subn(
        r"(\\end\{aligned\})\s*&\s*(\\left)",
        r"\1 \\qquad \2",
        repaired,
    )
    if separator_count:
        transforms.append("replace-outer-alignment-marker-with-spacing")

    repaired, arrow_count = re.subn(r"\\nto\b", r"\\to", repaired)
    if arrow_count:
        transforms.append("repair-ocr-n-to-arrow")

    trailing_end = re.search(
        r"(?:\\\\\s*)?\\end\{([A-Za-z*]+)\}\s*$", repaired
    )
    if trailing_end is not None:
        environment = trailing_end.group(1)
        begin_count = len(
            re.findall(rf"\\begin\{{{re.escape(environment)}\}}", repaired)
        )
        end_count = len(
            re.findall(rf"\\end\{{{re.escape(environment)}\}}", repaired)
        )
        prefix_stack: list[str] = []
        prefix_mismatch = False
        for token in ENVIRONMENT_TOKEN.finditer(repaired[: trailing_end.start()]):
            operation, prefix_environment = token.groups()
            if operation == "begin":
                prefix_stack.append(prefix_environment)
            elif prefix_stack and prefix_stack[-1] == prefix_environment:
                prefix_stack.pop()
            else:
                prefix_mismatch = True
                break
        if end_count > begin_count and not prefix_mismatch and not prefix_stack:
            repaired = repaired[: trailing_end.start()].rstrip()
            transforms.append("remove-orphan-trailing-environment-close")

    stack: list[str] = []
    mismatched = False
    for token in ENVIRONMENT_TOKEN.finditer(repaired):
        operation, environment = token.groups()
        if operation == "begin":
            stack.append(environment)
        elif stack and stack[-1] == environment:
            stack.pop()
        else:
            mismatched = True
            break
    if not mismatched and len(stack) == 1:
        environment = stack[0]
        repaired = repaired.rstrip() + rf"\end{{{environment}}}"
        transforms.append("close-single-trailing-environment")

    # A common OCR boundary defect in prose is an unmatched closing
    # parenthesis immediately before sentence punctuation, e.g. ``A + 2I)?``.
    # Only remove the punctuation-adjacent character when the complete prefix
    # is already balanced and there are no other unmatched delimiters.  This
    # is deliberately narrower than attempting to infer a missing opening
    # parenthesis and therefore cannot repair arbitrary malformed mathematics.
    orphan_parenthesis = re.match(r"^(?P<prefix>.*)\)(?P<punct>[?!.,;:])$", repaired, re.DOTALL)
    if orphan_parenthesis is not None:
        prefix = orphan_parenthesis.group("prefix")
        if (
            _balanced(prefix, "(", ")")
            and _balanced(prefix, "{", "}")
            and _balanced(prefix, "[", "]")
        ):
            repaired = prefix + orphan_parenthesis.group("punct")
            transforms.append("remove-orphan-trailing-parenthesis")
    return repaired, transforms


def _balanced(value: str, opening: str, closing: str) -> bool:
    depth = 0
    escaped = False
    for char in value:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _without_mixed_interval_delimiters(value: str) -> str:
    pattern = re.compile(r"(?<!\\)([\[(])([^\[\]()\n]{1,120},[^\[\]()\n]{1,120})([])])")

    def replace(match: re.Match[str]) -> str:
        opening, content, closing = match.groups()
        if (opening, closing) in {("(", "]"), ("[", ")")}:
            return f" {content} "
        return match.group(0)

    return pattern.sub(replace, value)


def formula_structure_errors(latex: str) -> list[str]:
    errors: list[str] = []
    delimiter_value = _without_mixed_interval_delimiters(latex)
    for opening, closing, name in (
        ("{", "}", "braces"),
        ("[", "]", "brackets"),
        ("(", ")", "parentheses"),
    ):
        if not _balanced(delimiter_value, opening, closing):
            errors.append(f"unbalanced_{name}")
    if Counter(re.findall(r"\\begin\s*\{([^}]+)\}", latex)) != Counter(
        re.findall(r"\\end\s*\{([^}]+)\}", latex)
    ):
        errors.append("environment_mismatch")
    if "\ufffd" in latex:
        errors.append("replacement_character")
    return errors


def formula_renderability_risks(latex: str) -> list[str]:
    """Return deterministic defects that require source-image fallback."""
    risks = formula_structure_errors(latex)
    for match in re.finditer(r"\\begin\s*\{array\}\s*\{([^}]*)\}", latex):
        preamble = match.group(1)
        if "=" in preamble:
            risks.append("unsupported_array_alignment")
            break
    for command in (r"\boldmath", r"\mathrel", r"\html@mathml"):
        if re.search(re.escape(command) + r"\b", latex):
            risks.append(f"unsupported_katex_command:{command[1:]}")
    # KaTeX rejects a second subscript on the same atom (for example
    # ``Px_{i}_{\\lambda_i}``). This is a renderability signal only; the
    # source LaTeX is preserved and a source-PDF crop is preferred to guessing
    # whether the author intended a grouped atom.
    if re.search(
        r"_(?:\{[^{}]*\}|[A-Za-z0-9])\s*_(?:\{[^{}]*\}|[A-Za-z0-9])",
        latex,
    ):
        risks.append("double_script")
    # ``\\left``/``\\right`` pairs are not covered by brace balancing because
    # their delimiters are escaped. An unmatched pair is a safe visual-fallback
    # trigger, not an instruction to synthesize the missing delimiter.
    left_delimiters = len(re.findall(r"\\left\b", latex))
    right_delimiters = len(re.findall(r"\\right\b", latex))
    if left_delimiters != right_delimiters:
        risks.append("delimiter_command_mismatch")
    return risks
