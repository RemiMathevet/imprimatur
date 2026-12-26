# Valeurs de référence de test_stats.py, calculées par R et ses paquets habituels. Écrit "R" dans test_stats.json, à côté des jeux d'essai.
# Rscript test_stats.R      (install.packages(c("irr", "pROC", "vcd", "PropCIs", "jsonlite")))
suppressMessages({library(jsonlite); library(irr); library(pROC); library(vcd); library(PropCIs)})
f <- "test_stats.json"; J <- fromJSON(f, simplifyVector = TRUE); D <- J$donnees; R <- list()
ic <- function(t) list(p = unname(t$p.value), bas = t$conf.int[1], haut = t$conf.int[2])

# deux groupes : Welch, Mann-Whitney exact (sans ex aequo) et approché (scores), Hodges-Lehmann
R$welch <- c(ic(t.test(D$x, D$y)), effet = mean(D$x) - mean(D$y))
w <- wilcox.test(D$x, D$y, conf.int = TRUE);          R$rangs <- c(ic(w), effet = unname(w$estimate))
w <- wilcox.test(D$sx, D$sy, conf.int = TRUE, exact = FALSE); R$rangs_scores <- c(ic(w), effet = unname(w$estimate))
w <- wilcox.test(D$gx, D$gy, conf.int = TRUE);        R$rangs_grands <- c(ic(w), effet = unname(w$estimate))
# appariés
R$t <- c(ic(t.test(D$avant, D$apres, paired = TRUE)), effet = mean(D$avant - D$apres))
w <- wilcox.test(D$avant, D$apres, paired = TRUE, conf.int = TRUE); R$wilcoxon <- c(ic(w), effet = unname(w$estimate))
w <- wilcox.test(D$sa, D$sb, paired = TRUE, conf.int = TRUE, exact = FALSE); R$wilcoxon_scores <- c(ic(w), effet = unname(w$estimate))
b <- D$change[1]; c <- D$change[2]; n <- D$change[3]; a <- -rev(diffpropci.mp(b, c, n, .95)$conf.int)      # ce paquet soustrait dans l'autre sens
R$mcnemar <- list(p = binom.test(b, b + c)$p.value, effet = (b - c) / n, bas = a[1], haut = a[2])
# fréquences
m <- D$deuxdeux; w1 <- prop.test(m[1, 1], sum(m[1, ]), correct = FALSE)$conf.int; w2 <- prop.test(m[2, 1], sum(m[2, ]), correct = FALSE)$conf.int; p1 <- m[1, 1] / sum(m[1, ]); p2 <- m[2, 1] / sum(m[2, ])
R$wilson <- list(bas = w1[1], haut = w1[2])
R$newcombe <- list(effet = p1 - p2, bas = p1 - p2 - sqrt((p1 - w1[1])^2 + (w2[2] - p2)^2), haut = p1 - p2 + sqrt((w1[2] - p1)^2 + (p2 - w2[1])^2))
R$khi2 <- list(p = chisq.test(m, correct = FALSE)$p.value); g <- fisher.test(m); R$fisher <- list(p = g$p.value, rc = unname(g$estimate), rc_bas = g$conf.int[1], rc_haut = g$conf.int[2])
R$khi2_niveaux <- list(p = chisq.test(D$niveaux, correct = FALSE)$p.value); set.seed(1); R$simule <- list(p = chisq.test(D$petits, simulate.p.value = TRUE, B = 1e6)$p.value)
# accord : vcd donne l'erreur-type de Fleiss, irr l'ICC
k <- Kappa(D$grades, weights = "Fleiss-Cohen"); s <- function(x) list(effet = unname(x["value"]), bas = unname(x["value"] - qnorm(.975) * x["ASE"]), haut = unname(x["value"] + qnorm(.975) * x["ASE"]))
R$kappa <- s(k$Unweighted); R$pondere <- s(k$Weighted); R$kappa_these <- s(Kappa(D$these)$Unweighted)
i <- icc(cbind(D$l1, D$l2), model = "twoway", type = "agreement", unit = "single"); d <- D$l1 - D$l2
R$icc <- list(effet = i$value, bas = i$lbound, haut = i$ubound, biais = mean(d), inf = mean(d) - qnorm(.975) * sd(d), sup = mean(d) + qnorm(.975) * sd(d))
# diagnostic
o <- roc(D$malade, D$score, levels = c(0, 1), direction = "<", quiet = TRUE); a <- ci.auc(o, method = "delong"); R$roc <- list(effet = a[2], bas = a[1], haut = a[3])
R$quartiles <- as.list(unname(quantile(D$x, c(.25, .5, .75))))
J$R <- R; J$version <- paste(R.version.string, paste(sapply(c("irr", "pROC", "vcd", "PropCIs"), function(p) paste(p, packageVersion(p))), collapse = ", "), sep = " ; ")
write(toJSON(J, auto_unbox = TRUE, digits = 15, pretty = FALSE), f)
