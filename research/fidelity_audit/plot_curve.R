# curve.py가 만든 curve.csv로 그림 두 장을 그린다.
#   왼쪽: 심판 AUC별 필요한 사람 라벨 비율 (%, classical 대비. PPI++ 실측, 이론값, PPI 실측)
#   오른쪽: 심판 AUC별 FDR과 power (0.5 임계값 vs conformal + BH)
#
# 사용 (RStudio에서 열어 경로만 바꾸거나, 터미널에서):
#   Rscript plot_curve.R results/curve_a02/curve.csv 0.2 results/curve_a02/curve_r.png

library(ggplot2)

args <- commandArgs(trailingOnly = TRUE)
csv_path <- if (length(args) >= 1) args[1] else "results/curve_a02/curve.csv"
alpha <- if (length(args) >= 2) as.numeric(args[2]) else 0.2
out_path <- if (length(args) >= 3) args[3] else sub("\\.csv$", "_r.png", csv_path)

d <- read.csv(csv_path, check.names = FALSE)

# 심판 이름을 짧게: 모델 크기만 남긴다
short_name <- function(x) {
  x <- sub("Qwen2.5-3B-Instruct", "3B", x)
  x <- sub("Qwen3-", "", x)
  x <- sub(":prefix", "", x)
  x <- sub("ensemble_mean", "mean", x)
  x <- sub("^backtrans\\[Qwen3-14B->Qwen3-(\\w+):.*\\]$", "backtrans \\1", x)
  x
}
d$label <- short_name(d$judge)

to_long <- function(df, cols, names) {
  do.call(rbind, lapply(seq_along(cols), function(i) {
    data.frame(auc = df$auc, label = df$label, value = df[[cols[i]]], what = names[i])
  }))
}

# 배수 대신 classical과 같은 정밀도에 필요한 사람 라벨 비율(%)로 그린다
for (k in c("eff_ppi++", "eff_ppi++_theory", "eff_ppi")) d[[k]] <- 100 / d[[k]]
eff <- to_long(d,
               c("eff_ppi++", "eff_ppi++_theory", "eff_ppi"),
               c("PPI++ (empirical)", "PPI++ (theory)", "PPI (empirical)"))
eff$panel <- "Human labels needed vs classical (%), n = 100"

sel <- to_long(d,
               c("naive_fdr", "conf_fdr", "conf_power"),
               c("Threshold 0.5: FDR", paste0("Conformal + BH: FDR (alpha = ", alpha, ")"), "Conformal + BH: power"))
sel$panel <- "Per-statement selection"

ref <- data.frame(panel = c(eff$panel[1], sel$panel[1]), y = c(100, alpha))
both <- rbind(eff, sel)
# 패널 순서: 필요한 라벨 먼저
lv <- c(eff$panel[1], sel$panel[1])
both$panel <- factor(both$panel, levels = lv)
ref$panel <- factor(ref$panel, levels = lv)

p <- ggplot(both, aes(auc, value, colour = what, shape = what)) +
  geom_hline(data = ref, aes(yintercept = y), linetype = "dashed", colour = "grey50") +
  geom_point(size = 2.6) +
  facet_wrap(~panel, scales = "free_y") +
  labs(x = "Judge AUC", y = NULL, colour = NULL, shape = NULL) +
  theme_bw(base_size = 11) +
  theme(legend.position = "bottom", panel.grid.minor = element_blank())

ggsave(out_path, p, width = 10, height = 4.6, dpi = 200)
cat("saved:", out_path, "\n")
