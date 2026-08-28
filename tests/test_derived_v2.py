"""Tests for QE .def format v2 consumption: helpdoc's synthesized ``derived="1"`` markers.

Format v2 replaces old-style ``<status>REQUIRED</status>`` lines with
helpdoc-derived requiredness: an entry needing a value now carries either a
bare ``<default derived="1">(required)</default>`` (unconditionally
required) or a ``<case derived="1">`` inside a ``kind="conditional"``
default (conditionally required, enforced by a generated
``@model_validator``). See ``xml2pydantic._get_default``,
``_var_is_required``, and ``_collect_conditional_requirements``.
"""

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytest.importorskip("defusedxml")

from defusedxml.ElementTree import fromstring

from pydantic_espresso.xml2pydantic import (
    InvalidXMLStructureError,
    _augment_description,
    _collect_conditional_requirements,
    _default_is_bare_derived,
    _get_default,
    _human_test,
    _ref_default_target,
    _translate_test,
    _var_is_required,
    convert_xml_file_to_model,
    convert_xml_tree_to_model,
)

DATA_DIR = Path(__file__).parent / "data"


def _load_generated_module(source: str, name: str, tmp_path: Path) -> ModuleType:
    """Write generated model source to disk and import it as a live module.

    A real file (not ``exec`` into a bare namespace) is required: the
    generated classes reference each other and themselves by name in string
    type annotations (``-> "PWInput"``), which pydantic resolves against the
    module's own namespace at class-creation time.
    """
    module_path = tmp_path / f"{name}.py"
    module_path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


@pytest.fixture(scope="module")
def pw_v2_module(tmp_path_factory: pytest.TempPathFactory) -> ModuleType:
    """Import the model generated from the fresh v2 PW.def XML."""
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_pw_v2.xml")
    assert executable == "pw"
    return _load_generated_module(source, "pw_v2_generated", tmp_path_factory.mktemp("pw_v2"))


@pytest.fixture(scope="module")
def kcw_v2_module(tmp_path_factory: pytest.TempPathFactory) -> ModuleType:
    """Import the model generated from the fresh v2 kcw.def XML."""
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_kcw_v2.xml")
    assert executable == "kcw"
    return _load_generated_module(source, "kcw_v2_generated", tmp_path_factory.mktemp("kcw_v2"))


@pytest.fixture(scope="module")
def pw2wannier90_v2_module(tmp_path_factory: pytest.TempPathFactory) -> ModuleType:
    """Import the model generated from the fresh v2 pw2wannier90.def XML."""
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_pw2wannier90_v2.xml")
    assert executable == "pw2wannier90"
    return _load_generated_module(
        source, "pw2wannier90_v2_generated", tmp_path_factory.mktemp("p2w_v2")
    )


@pytest.fixture(scope="module")
def ld1_v2_module(tmp_path_factory: pytest.TempPathFactory) -> ModuleType:
    """Import the model generated from the fresh v2 LD1.def XML."""
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_ld1_v2.xml")
    assert executable == "ld1"
    return _load_generated_module(source, "ld1_v2_generated", tmp_path_factory.mktemp("ld1_v2"))


# ---------------------------------------------------------------------------
# A. End-to-end: the real v2 XML converts without crashing.
# ---------------------------------------------------------------------------


def test_pw_v2_converts_end_to_end() -> None:
    """PW.def's fresh v2 XML converts to compilable source (no crash on derived markers)."""
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_pw_v2.xml")
    assert executable == "pw"
    compile(source, "input_pw_v2.xml", "exec")


def test_ld1_v2_converts_end_to_end() -> None:
    """LD1.def's fresh v2 XML converts to compilable source (no crash on derived markers)."""
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_ld1_v2.xml")
    assert executable == "ld1"
    compile(source, "input_ld1_v2.xml", "exec")


def test_pw_v2_module_imports(pw_v2_module: ModuleType) -> None:
    """The generated v2 PW source is not just compilable but importable/runnable."""
    assert hasattr(pw_v2_module, "PWInput")
    assert hasattr(pw_v2_module, "SystemNamelist")


# ---------------------------------------------------------------------------
# B. Bare derived defaults -> unconditionally required (item 1 + 2).
# ---------------------------------------------------------------------------


def test_get_default_bare_derived_does_not_crash() -> None:
    """A numeric bare ``derived="1"`` default no longer crashes on ``int("(required)")``.

    Negative control: before the fix, this exact shape raised
    ``InvalidXMLStructureError`` from ``_sanitize_numeric`` (see
    ``_literal_default``); ``_get_default`` now special-cases it structurally
    via ``_default_is_bare_derived`` rather than trying to parse the sentinel.
    """
    elem = fromstring('<default derived="1"> (required) </default>')
    assert _default_is_bare_derived(elem)
    assert _get_default("nat", int, elem) == ("None", None)


def test_get_default_bare_derived_string_type_not_corrupted() -> None:
    """A string-typed bare derived default does not ship ``"(required)"`` as a literal value.

    This is the ``file_pseudopw`` corruption from the ticket: before the fix,
    a string field's ``(required)`` sentinel silently became a real string
    default rather than a requiredness marker.
    """
    elem = fromstring('<default derived="1"> (required) </default>')
    default_str, payload = _get_default("file_pseudopw", str, elem)
    assert default_str == "None"
    assert payload is None


def test_var_is_required_true_for_bare_derived_default() -> None:
    """``_var_is_required`` recognizes a bare derived default as REQUIRED."""
    var = fromstring(
        '<var name="nat" type="INTEGER"><default derived="1"> (required) </default></var>'
    )
    assert _var_is_required(var)


def test_literal_default_unaffected_by_derived_check() -> None:
    """A literal (non-derived) default is parsed exactly as before."""
    elem = fromstring("<default>42</default>")
    assert _get_default("foo", int, elem) == ("42", None)


def test_ibrav_class_fields_required(pw_v2_module: ModuleType) -> None:
    """``nat``/``ntyp``/``ecutwfc`` (bare derived) are true pydantic-required fields."""
    system_namelist = pw_v2_module.SystemNamelist
    for field_name in ("nat", "ntyp", "ecutwfc"):
        field = system_namelist.model_fields[field_name]
        assert field.is_required(), f"{field_name} should be required"


def test_file_pseudopw_optional_and_typed_correctly(ld1_v2_module: ModuleType) -> None:
    """``file_pseudopw`` is optional and typed ``str``, never defaulted to ``"(required)"``.

    ld1.x reads a blank name as "generate and test the pseudopotential, do
    not write it out", so the entry carries no requiredness marker at all.
    """
    field = ld1_v2_module.InputpNamelist.model_fields["file_pseudopw"]
    assert not field.is_required()
    assert field.annotation == (str | None)


# ---------------------------------------------------------------------------
# C. Conditionally-required fields -> stay Optional + generated model_validator
#    (item 3).
# ---------------------------------------------------------------------------


def test_get_default_conditional_derived_case_excluded_from_stash() -> None:
    """A derived ``<case>`` carries no literal value and is dropped from the stash."""
    elem = fromstring(
        '<default kind="conditional">'
        '<case test="@ref lgcscf /= .TRUE.">1.0E+99</case>'
        '<case derived="1"> (required) </case>'
        "</default>"
    )
    default_str, payload = _get_default("gcscf_mu", float, elem)
    assert default_str == "None"
    assert payload is not None
    cases = payload["conditional_default"]
    assert len(cases) == 1
    assert cases[0]["value"] == "1.0E+99"


def test_get_default_conditional_all_derived_yields_no_payload() -> None:
    """A conditional default whose only case is derived stashes nothing (fcp_mu shape)."""
    elem = fromstring(
        '<default kind="conditional" derived="1">'
        '<case test="@ref lfcp == .TRUE." derived="1"> (required) </case>'
        "</default>"
    )
    assert _get_default("fcp_mu", float, elem) == ("None", None)


def test_get_default_conditional_ref_value_is_structured() -> None:
    """A ``<ref>`` nested in a case value is kept structured, not flattened to prose."""
    elem = fromstring(
        '<default kind="conditional">'
        '<case test="@ref lloc &gt;= 0"><ref>rcut</ref></case>'
        '<case test="@ref lloc &lt; 0" derived="1"> (required) </case>'
        "</default>"
    )
    _, payload = _get_default("rcloc", float, elem)
    assert payload is not None
    cases = payload["conditional_default"]
    assert len(cases) == 1
    assert cases[0]["value_ref"] == "rcut"
    assert "value" not in cases[0]


_PW_FCP_XML = (
    '<input program="pw.x">'
    '<namelist name="CONTROL">'
    '<var name="lfcp" type="LOGICAL"><default>.false.</default></var>'
    "</namelist>"
    '<namelist name="FCP">'
    '<var name="fcp_mu" type="REAL">'
    '<default kind="conditional" derived="1">'
    '<case test="@ref lfcp == .TRUE." derived="1"> (required) </case>'
    "</default>"
    "</var>"
    "</namelist>"
    "</input>"
)


def test_collect_conditional_requirements_fcp_mu() -> None:
    """The FCP/CONTROL cross-namelist ``fcp_mu`` spec resolves to a root-level condition."""
    root = fromstring(_PW_FCP_XML)
    specs = _collect_conditional_requirements(root)
    assert len(specs) == 1
    namelist_field, field_name, condition, human_test = specs[0]
    assert namelist_field == "fcp"
    assert field_name == "fcp_mu"
    assert condition == "self.control.lfcp is True"
    assert "lfcp == .TRUE." in human_test


def test_fcp_mu_validator_fires_when_lfcp_true_and_fcp_mu_omitted(
    pw_v2_module: ModuleType,
) -> None:
    """The generated root validator raises when ``lfcp=True`` and ``fcp_mu`` is unset."""
    with pytest.raises(Exception, match="fcp_mu is required") as exc_info:
        _build_minimal_pw_input(pw_v2_module, control_overrides={"lfcp": True})
    assert "fcp_mu" in str(exc_info.value)


def test_fcp_mu_validator_silent_when_lfcp_false(pw_v2_module: ModuleType) -> None:
    """Negative control: the validator does not fire when ``lfcp`` is not set to True."""
    inp = _build_minimal_pw_input(pw_v2_module, control_overrides={"lfcp": False})
    assert inp.fcp.fcp_mu is None


def test_fcp_mu_validator_silent_when_fcp_mu_supplied(pw_v2_module: ModuleType) -> None:
    """The validator does not fire when ``fcp_mu`` is actually supplied."""
    inp = _build_minimal_pw_input(
        pw_v2_module, control_overrides={"lfcp": True}, fcp={"fcp_mu": 0.1}
    )
    assert inp.fcp.fcp_mu == 0.1


def test_ibrav_required_when_space_group_not_set(pw_v2_module: ModuleType) -> None:
    """``ibrav`` (conditional derived fallback, negating ``space_group /= 0``) is enforced."""
    with pytest.raises(Exception, match="ibrav is required"):
        _build_minimal_pw_input(pw_v2_module, system_overrides={"ibrav": None})


def _build_minimal_pw_input(
    module: ModuleType,
    control_overrides: dict[str, Any] | None = None,
    system_overrides: dict[str, Any] | None = None,
    **extra: Any,
) -> Any:
    """Construct a minimal valid ``PWInput`` from the generated v2 module, with overrides.

    A ``None`` value in ``system_overrides`` removes that key entirely (used
    to omit ``ibrav``, e.g. to exercise its conditional requiredness).
    """
    system = {"ibrav": 0, "nat": 1, "ntyp": 1, "ecutwfc": 30.0}
    system.update(system_overrides or {})
    system = {k: v for k, v in system.items() if v is not None}
    return module.PWInput(
        control={"calculation": "scf", **(control_overrides or {})},
        system=system,
        cell_parameters={"unit": "alat", "vectors": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
        atomic_positions={
            "unit": "alat",
            "positions": [{"species": "H", "position": [0, 0, 0]}],
        },
        k_points={"kind": "gamma"},
        **extra,
    )


# ---------------------------------------------------------------------------
# D. `.and.`/`.or.` v2 test-grammar translation.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        ("@ref lfcp == .TRUE.", "self.control.lfcp is True"),
        ("@ref trism /= .TRUE.", "self.control.trism is not True"),
        ("@ref electron_phonon /= 'ahc'", 'self.inputph.electron_phonon != "ahc"'),
        ("@ref space_group /= 0", "self.system.space_group != 0"),
    ],
)
def test_translate_test_single_clause(test: str, expected: str) -> None:
    """A single ``@ref name op value`` clause translates to the expected python expression."""
    homes = {
        "lfcp": ["CONTROL"],
        "trism": ["CONTROL"],
        "electron_phonon": ["INPUTPH"],
        "space_group": ["SYSTEM"],
    }
    owner = {
        "lfcp": "FCP",
        "trism": "RISM",
        "electron_phonon": "INPUTPH",
        "space_group": "SYSTEM",
    }
    name = test.split()[1]
    assert _translate_test(test, owner[name], homes) == expected


def test_translate_test_and_conjunction() -> None:
    """``.and.``-joined clauses become a python ``and`` expression (LD1's rcloc test)."""
    homes = {"lloc": ["INPUTP"], "iswitch": ["INPUT"]}
    result = _translate_test("@ref lloc < 0 .and. @ref iswitch == 3", "INPUTP", homes)
    assert result == (
        "(self.inputp.lloc is not None and self.inputp.lloc < 0) and (self.input.iswitch == 3)"
    )


def test_translate_test_or_disjunction() -> None:
    """``.or.``-joined clauses become a python ``or`` expression."""
    homes = {"ion_dynamics": ["IONS"]}
    result = _translate_test(
        "@ref ion_dynamics == 'damp' .or. @ref ion_dynamics == 'verlet'", "IONS", homes
    )
    assert result == '(self.ions.ion_dynamics == "damp") or (self.ions.ion_dynamics == "verlet")'


def test_translate_test_mixed_and_or_binds_and_tighter() -> None:
    """``.and.`` binds tighter than ``.or.``, as the format's own parser has it."""
    homes = {"a": ["NL"], "b": ["NL"], "c": ["NL"]}
    result = _translate_test("@ref a == 1 .and. @ref b == 2 .or. @ref c == 3", "NL", homes)
    assert result == "((self.nl.a == 1) and (self.nl.b == 2)) or (self.nl.c == 3)"


def test_translate_test_parentheses_override_precedence() -> None:
    """Parentheses group as written (LD1's ``(@ref lpaw .and. ...) .or. ...`` shape)."""
    homes = {"a": ["NL"], "b": ["NL"], "c": ["NL"]}
    result = _translate_test("(@ref a == 1 .or. @ref b == 2) .and. @ref c == 3", "NL", homes)
    assert result == "((self.nl.a == 1) or (self.nl.b == 2)) and (self.nl.c == 3)"


def test_translate_test_not_negates_its_primary() -> None:
    """``.not.`` negates the operand that follows it, spaced or not."""
    homes = {"vdw": ["INPUT"], "iswitch": ["INPUT"]}
    result = _translate_test("@ref iswitch==1 .and. .not.@ref vdw", "INPUT", homes)
    assert result == "(self.input.iswitch == 1) and (not (bool(self.input.vdw)))"


def test_translate_test_c_style_connectives() -> None:
    """``||`` and ``&&`` are the same connectives as ``.or.`` and ``.and.``."""
    homes = {"calculation": ["CONTROL"]}
    result = _translate_test(
        "@ref calculation=='scf' || @ref calculation=='nscf'", "CONTROL", homes
    )
    assert result == '(self.control.calculation == "scf") or (self.control.calculation == "nscf")'


def test_translate_test_is_set() -> None:
    """``@ref x is set`` asks whether the field carries a value."""
    homes = {"nat_todo": ["INPUTPH"]}
    assert _translate_test("@ref nat_todo is set", "INPUTPH", homes) == (
        "self.inputph.nat_todo is not None"
    )


def test_translate_test_is_logical() -> None:
    """``@ref x is .TRUE.`` is an identity test on the logical value."""
    homes = {"kcw_at_ks": ["CONTROL"]}
    assert _translate_test("@ref kcw_at_ks is .TRUE.", "CONTROL", homes) == (
        "self.control.kcw_at_ks is True"
    )


def test_translate_test_bare_ref_is_its_own_condition() -> None:
    """A lone ``@ref`` operand is a logical variable used as the condition (PH's lraman)."""
    homes = {"lraman": ["INPUTPH"], "elop": ["INPUTPH"]}
    result = _translate_test("@ref lraman .or. @ref elop", "INPUTPH", homes)
    assert result == "(bool(self.inputph.lraman)) or (bool(self.inputph.elop))"


def test_translate_test_ordering_comparison_guards_unset_field() -> None:
    """An ordering comparison guards against an unset field rather than raising TypeError."""
    homes = {"lloc": ["INPUTP"]}
    assert _translate_test("@ref lloc < 0", "INPUTP", homes) == (
        "self.inputp.lloc is not None and self.inputp.lloc < 0"
    )


def test_translate_test_bare_name_refused() -> None:
    """A name written without ``@ref`` is a literal the format never resolves, so it is refused."""
    homes = {"rel": ["INPUT"]}
    with pytest.raises(InvalidXMLStructureError, match=r"bare literal|two literals"):
        _translate_test("rel = 2", "INPUT", homes)


def test_translate_test_component_ref_refused() -> None:
    """``@ref drho_star%open`` names a component the model has no field for."""
    homes = {"drho_star": ["INPUTPH"]}
    with pytest.raises(InvalidXMLStructureError, match="component"):
        _translate_test("@ref drho_star%open", "INPUTPH", homes)


def test_human_test_drops_ref_and_spaces_tokens() -> None:
    """The human rendering drops ``@ref`` even when it is not space-separated."""
    assert _human_test("@ref iswitch==1 .and. .not.@ref vdw") == "iswitch == 1 .and. .not. vdw"


def test_human_test_keeps_free_text_of_a_v1_case() -> None:
    """A format-version 1 case "test" is free text, kept as written with ``@ref`` dropped."""
    assert _human_test("variable-cell @ref calculation") == "variable-cell calculation"


def test_translate_test_unresolvable_ref_raises() -> None:
    """A ``@ref`` to an undeclared variable raises rather than emitting broken code."""
    with pytest.raises(InvalidXMLStructureError):
        _translate_test("@ref nope == 1", "NL", {})


def test_translate_test_ambiguous_ref_raises() -> None:
    """A ``@ref`` declared in two other namelists is refused rather than guessed at."""
    homes = {"prefix": ["A", "B"]}
    with pytest.raises(InvalidXMLStructureError):
        _translate_test("@ref prefix == 'x'", "C", homes)


# ---------------------------------------------------------------------------
# E. kind="ref" defaults document their target; they do not supply a value.
# ---------------------------------------------------------------------------


def test_ref_default_target_read_from_element_text() -> None:
    """A ``kind="ref"`` target is written as the element's own text."""
    elem = fromstring('<default kind="ref"> outdir </default>')
    assert _ref_default_target(elem) == "outdir"


def test_ref_default_target_read_from_ref_child() -> None:
    """A ``<ref>`` child is read too: a ``<case>`` value spells the same thing that way."""
    elem = fromstring('<default kind="ref"><ref>outdir</ref></default>')
    assert _ref_default_target(elem) == "outdir"


def test_ref_default_stashed_and_documented() -> None:
    """``wfcdir``'s target reaches both the schema payload and the description."""
    xml = (
        '<input program="pw.x">'
        '<namelist name="CONTROL">'
        '<var name="outdir" type="CHARACTER"><default>&apos;./&apos;</default></var>'
        '<var name="wfcdir" type="CHARACTER">'
        '<default kind="ref"> outdir </default>'
        "<info>Where to store per-processor files.</info>"
        "</var>"
        "</namelist>"
        "</input>"
    )
    source = convert_xml_tree_to_model(fromstring(xml))
    assert '"default_ref": "outdir"' in source
    assert "Default: see `outdir`." in source


def test_ref_default_leaves_the_field_unset(pw_v2_module: ModuleType) -> None:
    """``wfcdir`` keeps no python default: QE, not the model, decides the fallback.

    Filling it here would write an ``wfcdir`` line into every generated input
    file, including runs that never asked for one.
    """
    inp = _build_minimal_pw_input(pw_v2_module, control_overrides={"outdir": "/scratch/run1"})
    assert inp.control.wfcdir is None
    assert "wfcdir" not in str(inp)


# ---------------------------------------------------------------------------
# F. computed/expr description-only annotations + obsolescent (items 4 + 6).
# ---------------------------------------------------------------------------


def test_augment_description_computed_default() -> None:
    """A ``kind="computed"`` default appends a description note, without fabricating a value."""
    element = fromstring(
        '<var name="nbnd" type="INTEGER"><default kind="computed"> internal </default></var>'
    )
    result = _augment_description("Number of bands.", element)
    assert result == "Number of bands.\nDefault: (internal)."


def test_augment_description_expr_default() -> None:
    """A ``kind="expr"`` default documents the expression, without evaluating it."""
    element = fromstring(
        '<var name="ecutrho" type="REAL"><default kind="expr">4 * ecutwfc</default></var>'
    )
    result = _augment_description("Charge density cutoff.", element)
    assert "Default: `4 * ecutwfc`." in result


def test_augment_description_no_default_unaffected() -> None:
    """A var with no ``<default>`` gets no note appended."""
    element = fromstring('<var name="foo" type="INTEGER"/>')
    assert _augment_description("Some field.", element) == "Some field."


def test_augment_description_no_blank_whitespace_line() -> None:
    """The appended note is single-newline separated (no whitespace-only blank line)."""
    element = fromstring(
        '<var name="nbnd" type="INTEGER"><default kind="computed">internal</default></var>'
    )
    result = _augment_description("desc", element)
    assert "\n\n" not in result
    for line in result.split("\n"):
        assert line == line.rstrip()


def test_obsolescent_appends_deprecation_note() -> None:
    """An ``<obsolescent>`` child appends a ``Deprecated:`` sentence to the description."""
    element = fromstring(
        '<var name="london" type="LOGICAL">'
        "<default>.false.</default>"
        "<obsolescent> same as <ref>vdw_corr</ref>=&apos;DFT-D&apos; </obsolescent>"
        "</var>"
    )
    result = _augment_description("Old DFT-D dispersion switch.", element)
    assert "Deprecated:" in result
    assert "vdw_corr" in result


def test_obsolescent_text_present_in_pw_v2_source() -> None:
    """The fresh v2 PW source carries the ``london``/``xdm`` deprecation notes end to end."""
    source, _ = convert_xml_file_to_model(DATA_DIR / "input_pw_v2.xml")
    assert "Deprecated:" in source
    assert source.count("Deprecated:") >= 2


# ---------------------------------------------------------------------------
# G. Full-suite regeneration is unaffected on non-derived XML (v1 parity).
# ---------------------------------------------------------------------------


def test_v1_reference_xml_unaffected_by_derived_handling() -> None:
    """The committed v1 pw.x XML fixture (no ``derived=`` markers) still converts cleanly.

    No conditional-requiredness validator is generated: v1 XML never carries
    a `derived="1"` marker, so `_collect_conditional_requirements` finds
    nothing to enforce.
    """
    source, executable = convert_xml_file_to_model(DATA_DIR / "input_pw.xml")
    assert executable == "pw"
    compile(source, "input_pw.xml", "exec")
    assert "_required(self)" not in source


def test_convert_xml_tree_to_model_signature_accepts_no_specs() -> None:
    """``convert_xml_tree_to_model`` works standalone without pre-built spec lists."""
    xml = (
        '<input program="foo.x">'
        '<namelist name="BAR"><var name="x" type="INTEGER"><default>1</default></var>'
        "</namelist></input>"
    )
    source = convert_xml_tree_to_model(fromstring(xml))
    # The executable prefix is uppercased verbatim (PWInput, PHInput, LD1Input, ...).
    assert "class FOOInput(EspressoInput):" in source


# ---------------------------------------------------------------------------
# H. Per-file requiredness, pinned against the six converted .def files.
# ---------------------------------------------------------------------------

# The requiredness every converted file states, as the shipped manual prints
# it: an entry with no default of its own is required outright, and one whose
# conditional default leaves a gap is required exactly where the gap is.
# Card entries are excluded: cards are hand-written models, not generated.
_V2_REQUIREDNESS = {
    "input_pw_v2.xml": (["ecutwfc", "nat", "ntyp"], ["fcp_mu", "gcscf_mu", "ibrav", "nsolv"]),
    "input_ph_v2.xml": ([], ["ahc_nbnd", "nq1", "nq2", "nq3"]),
    "input_ld1_v2.xml": ([], ["file_pseudo", "pseudotype", "rcloc", "rcutv"]),
    "input_kcw_v2.xml": (["calculation", "mp1", "mp2", "mp3"], []),
    "input_projwfc_v2.xml": ([], []),
    "input_pw2wannier90_v2.xml": ([], []),
}


@pytest.mark.parametrize(("fixture", "expected"), sorted(_V2_REQUIREDNESS.items()))
def test_required_field_sets_per_file(
    fixture: str, expected: tuple[list[str], list[str]], tmp_path: Path
) -> None:
    """Each converted file's required and conditionally-required entries are the stated ones."""
    expected_required, expected_conditional = expected
    source, executable = convert_xml_file_to_model(DATA_DIR / fixture)
    module = _load_generated_module(source, f"{executable}_req_check", tmp_path)
    model = getattr(module, f"{executable.upper()}Input")

    required = []
    for namelist_field in model.model_fields.values():
        inner = getattr(namelist_field.annotation, "model_fields", None)
        if inner is None:
            continue  # a card, whose model is hand-written
        required += [name for name, info in inner.items() if info.is_required()]
    assert sorted(required) == expected_required

    conditional = re.findall(r"def check_(\w+)_required\(", source)
    assert sorted(conditional) == expected_conditional


def test_conditional_validators_do_not_double_as_plain_required(tmp_path: Path) -> None:
    """Negative control: a conditionally-required entry is never pydantic-required as well.

    Were it both, an input that does not meet the condition would be refused
    for a field QE never asks for.
    """
    source, _ = convert_xml_file_to_model(DATA_DIR / "input_pw_v2.xml")
    module = _load_generated_module(source, "pw_cond_check", tmp_path)
    assert not module.SystemNamelist.model_fields["ibrav"].is_required()
    assert not module.FcpNamelist.model_fields["fcp_mu"].is_required()


def test_pseudotype_required_only_when_iswitch_is_three(ld1_v2_module: ModuleType) -> None:
    """LD1's ``pseudotype`` is demanded under ``iswitch=3`` and left alone otherwise."""
    with pytest.raises(Exception, match="pseudotype is required"):
        ld1_v2_module.LD1Input(input={"iswitch": 3, "atom": "Si"})
    accepted = ld1_v2_module.LD1Input(input={"iswitch": 1, "atom": "Si"})
    assert accepted.inputp.pseudotype is None


def test_rcloc_reproduces_the_manuals_own_example(ld1_v2_module: ModuleType) -> None:
    """``rcloc`` is demanded when ``lloc < 0`` (its default) and ``iswitch == 3``, not otherwise."""
    with pytest.raises(Exception, match="rcloc is required"):
        ld1_v2_module.LD1Input(input={"iswitch": 3, "atom": "Si"}, inputp={"pseudotype": 1})
    accepted = ld1_v2_module.LD1Input(
        input={"iswitch": 3, "atom": "Si"}, inputp={"pseudotype": 1, "lloc": 0}
    )
    assert accepted.inputp.rcloc is None


# ---------------------------------------------------------------------------
# I. A shared <vargroup> default that is a requiredness marker.
# ---------------------------------------------------------------------------


def test_vargroup_shared_derived_default_makes_every_member_required(
    kcw_v2_module: ModuleType,
) -> None:
    """Members sharing one derived default are each required (kcw's ``mp1``/``mp2``/``mp3``).

    Negative control: before the fix the shared marker was broadcast as the
    literal text ``(required)`` and conversion died parsing it as an int.
    """
    for name in ("mp1", "mp2", "mp3"):
        assert kcw_v2_module.ControlNamelist.model_fields[name].is_required()


# ---------------------------------------------------------------------------
# J. A -label branch is an enumeration of syntax variants, not a condition.
# ---------------------------------------------------------------------------

_LABELLED_CHOOSE_XML = (
    '<input program="foo.x" format_version="2">'
    '<namelist name="BAR">'
    '<var name="always" type="INTEGER"><default>1</default></var>'
    "<choose>"
    '<when label="DFT+U"><var name="u_value" type="REAL"><info>U.</info></var></when>'
    '<elsewhen label="DFT+U+V"><var name="v_value" type="REAL"><info>V.</info></var></elsewhen>'
    "</choose>"
    "</namelist>"
    "</input>"
)


def test_labelled_branch_entries_are_optional(tmp_path: Path) -> None:
    """Every entry under a ``-label`` branch is one the caller may leave out."""
    source = convert_xml_tree_to_model(fromstring(_LABELLED_CHOOSE_XML))
    module = _load_generated_module(source, "labelled_generated", tmp_path)
    fields = module.BarNamelist.model_fields
    assert not fields["u_value"].is_required()
    assert not fields["v_value"].is_required()
    assert module.FOOInput().bar.u_value is None


def test_labelled_branch_is_not_a_discriminator(tmp_path: Path) -> None:
    """A labelled ``<choose>`` builds one class, not a discriminated union of variants."""
    source = convert_xml_tree_to_model(fromstring(_LABELLED_CHOOSE_XML))
    assert "discriminator=" not in source
    module = _load_generated_module(source, "labelled_not_discriminated", tmp_path)
    both = module.FOOInput(bar={"u_value": 4.0, "v_value": 1.0})
    assert (both.bar.u_value, both.bar.v_value) == (4.0, 1.0)


def test_labelled_branch_heading_becomes_documentation(tmp_path: Path) -> None:
    """The label text reaches the reader as prose; it is never evaluated."""
    source = convert_xml_tree_to_model(fromstring(_LABELLED_CHOOSE_XML))
    module = _load_generated_module(source, "labelled_documented", tmp_path)
    assert 'Only used in the "DFT+U" form' in module.BarNamelist.model_fields["u_value"].description


# ---------------------------------------------------------------------------
# K. Open-ended dimensions.
# ---------------------------------------------------------------------------


def test_open_ended_dimension_is_a_list(pw2wannier90_v2_module: ModuleType) -> None:
    """``-end *`` means as many entries as the input gives, so the field is a ``list``."""
    field = pw2wannier90_v2_module.InputppNamelist.model_fields["atom_proj_exclude"]
    assert field.annotation == list[int]
    inp = pw2wannier90_v2_module.PW2WANNIER90Input(inputpp={"atom_proj_exclude": [1, 2, 3]})
    assert inp.inputpp.atom_proj_exclude == [1, 2, 3]
    assert (
        pw2wannier90_v2_module.PW2WANNIER90Input(
            inputpp={"atom_proj_exclude": []}
        ).inputpp.atom_proj_exclude
        == []
    )


# ---------------------------------------------------------------------------
# L. The generated source obeys the project's own line budget.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", sorted(_V2_REQUIREDNESS))
def test_generated_source_lines_fit_the_line_budget(fixture: str) -> None:
    """No generated line is wider than the formatter allows (the validators are the risk)."""
    source, _ = convert_xml_file_to_model(DATA_DIR / fixture)
    too_long = [line for line in source.splitlines() if len(line) > 100]
    assert too_long == []
