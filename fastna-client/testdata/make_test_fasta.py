import random
import sys

GFP = "MSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITHGMDELYK"
# One common E. coli codon per amino acid
CODON = dict(
    A="GCG",
    R="CGT",
    N="AAC",
    D="GAT",
    C="TGC",
    Q="CAG",
    E="GAA",
    G="GGC",
    H="CAT",
    I="ATT",
    L="CTG",
    K="AAA",
    M="ATG",
    F="TTT",
    P="CCG",
    S="AGC",
    T="ACC",
    W="TGG",
    Y="TAT",
    V="GTG",
)
assert (
    len(GFP) == 238 and GFP[64:67] == "SYG" and GFP.startswith("MSKGE") and GFP.endswith("MDELYK")
)
gfp_dna = "".join(CODON[a] for a in GFP) + "TAA"
rng = random.Random(20261128)
rand = "".join(rng.choice("ACGT") for _ in range(1000))
bad = "ATGGCTAGCAAAGGAXXXXGAAGAACTGTTCJJJACCGGTGTTGTTCCGATC"
out = sys.argv[1]
with open(out, "w") as f:
    for name, s in [
        ("gfp_backtranslated", gfp_dna),
        ("random_1000_seed20261128", rand),
        ("malformed_XJ", bad),
    ]:
        f.write(f">{name}\n")
        for i in range(0, len(s), 70):
            f.write(s[i : i + 70] + "\n")
print("bases:", len(gfp_dna), len(rand), len(bad), "total", len(gfp_dna) + len(rand) + len(bad))
