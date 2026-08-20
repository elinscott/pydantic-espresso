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
    _collect_ref_defaults,
    _default_is_bare_derived,
    _get_default,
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


def test_file_pseudopw_required_and_typed_correctly(ld1_v2_module: ModuleType) -> None:
    """``file_pseudopw`` (bare derived) is required and typed ``str``, never ``"(required)"``."""
    field = ld1_v2_module.InputpNamelist.model_fields["file_pseudopw"]
    assert field.is_required()
    assert field.annotation is str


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
    assert result == "(self.inputp.lloc < 0) and (self.input.iswitch == 3)"


def test_translate_test_or_disjunction() -> None:
    """``.or.``-joined clauses become a python ``or`` expression."""
    homes = {"ion_dynamics": ["IONS"]}
    result = _translate_test(
        "@ref ion_dynamics == 'damp' .or. @ref ion_dynamics == 'verlet'", "IONS", homes
    )
    assert result == '(self.ions.ion_dynamics == "damp") or (self.ions.ion_dynamics == "verlet")'


def test_translate_test_mixed_and_or_raises() -> None:
    """Mixing ``.and.``/``.or.`` in one test raises rather than guessing precedence."""
    homes = {"a": ["NL"], "b": ["NL"], "c": ["NL"]}
    with pytest.raises(InvalidXMLStructureError):
        _translate_test("@ref a == 1 .and. @ref b == 2 .or. @ref c == 3", "NL", homes)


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
# E. kind="ref" fill-validators (item 4).
# ---------------------------------------------------------------------------

_PW_WFCDIR_XML = (
    '<input program="pw.x">'
    '<namelist name="CONTROL">'
    '<var name="outdir" type="CHARACTER"><default>&apos;./&apos;</default></var>'
    '<var name="wfcdir" type="CHARACTER">'
    '<default kind="ref"><ref>outdir</ref></default>'
    "</var>"
    "</namelist>"
    "</input>"
)


def test_collect_ref_defaults_wfcdir() -> None:
    """``wfcdir``'s ``kind="ref"`` default resolves to a same-namelist fill spec."""
    root = fromstring(_PW_WFCDIR_XML)
    specs = _collect_ref_defaults(root)
    assert specs == [("control", "wfcdir", "control", "outdir")]


def test_collect_ref_defaults_skips_unresolvable_ref() -> None:
    """A ``<ref>`` to a name no namelist declares (a card-only field) is skipped, not fatal."""
    xml = (
        '<input program="bands.x">'
        '<namelist name="BANDS">'
        '<var name="degauss" type="REAL">'
        '<default kind="ref"><ref>npk</ref></default>'
        "</var>"
        "</namelist>"
        "</input>"
    )
    assert _collect_ref_defaults(fromstring(xml)) == []


def test_collect_ref_defaults_skips_empty_ref() -> None:
    """A ``<ref>`` with no name (seen in the wild) has nothing to resolve."""
    xml = (
        '<input program="ld1.x">'
        '<namelist name="TEST">'
        '<var name="lsdts" type="INTEGER">'
        '<default kind="ref"><ref></ref></default>'
        "</var>"
        "</namelist>"
        "</input>"
    )
    assert _collect_ref_defaults(fromstring(xml)) == []


def test_wfcdir_fills_from_outdir(pw_v2_module: ModuleType) -> None:
    """End to end: an unset ``wfcdir`` is filled from ``outdir`` after construction."""
    inp = _build_minimal_pw_input(pw_v2_module, control_overrides={"outdir": "/scratch/run1"})
    # outdir/wfcdir are typed as Path (see xml2pydantic._get_var_type).
    assert str(inp.control.wfcdir) == "/scratch/run1"
    assert inp.control.wfcdir == inp.control.outdir


def test_wfcdir_explicit_value_not_overwritten(pw_v2_module: ModuleType) -> None:
    """Negative control: an explicitly-set ``wfcdir`` is left alone, not overwritten."""
    inp = _build_minimal_pw_input(
        pw_v2_module, control_overrides={"outdir": "/scratch/run1", "wfcdir": "/scratch/wfc"}
    )
    assert str(inp.control.wfcdir) == "/scratch/wfc"


# ---------------------------------------------------------------------------
# F. computed/expr description-only annotations + obsolescent (items 4 + 6).
# ---------------------------------------------------------------------------


def test_augment_description_computed_default() -> None:
    """A ``kind="computed"`` default appends a description note, without fabricating a value."""
    element = fromstring(
        '<var name="nbnd" type="INTEGER"><default kind="computed"> internal </default></var>'
    )
    result = _augment_description("Number of bands.", element)
    assert result == "Number of bands.\nComputed internally by QE."


def test_augment_description_expr_default() -> None:
    """A ``kind="expr"`` default documents the expression, without evaluating it."""
    element = fromstring(
        '<var name="ecutrho" type="REAL"><default kind="expr">4 * ecutwfc</default></var>'
    )
    result = _augment_description("Charge density cutoff.", element)
    assert "Computed as `4 * ecutwfc`." in result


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
