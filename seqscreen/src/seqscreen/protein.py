"""Back-translation: protein to one possible DNA coding sequence.

FAST-NA and commec take DNA. Many codings exist for one protein (most amino acids have several codons), so
this uses one fixed, common codon per amino acid. Both tools also compare at the protein level, so the
choice should matter little, but that has not been measured (see docs/DESIGN_QUESTIONS.md).
"""

CODON = {
    "A": "GCG", "R": "CGT", "N": "AAC", "D": "GAT", "C": "TGC", "Q": "CAG", "E": "GAA", "G": "GGC",
    "H": "CAT", "I": "ATT", "L": "CTG", "K": "AAA", "M": "ATG", "F": "TTT", "P": "CCG", "S": "AGC",
    "T": "ACC", "W": "TGG", "Y": "TAT", "V": "GTG", "*": "TAA",
}  # fmt: skip


def backtranslate(protein: str) -> str:
    """Unknown residues (X) become NNN."""
    return "".join(CODON.get(residue, "NNN") for residue in protein.upper())
