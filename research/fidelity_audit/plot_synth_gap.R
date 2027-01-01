# synth_gap.py가 만든 synth_gap.csv를 그린다.
#   왼쪽: 합성 오류 AUC와 실제 오류 AUC (모델 크기별)
#   오른쪽: direct + back-translation에 FormalRx를 더했을 때 필요한 human label 이론값 감소, bootstrap 95% 구간
#   Rscript plot_synth_gap.R results/formalrx/synth_gap.csv results/formalrx/synth_gap_r.png

library(ggplot2)

args <- commandArgs(trailingOnly = TRUE)
csv_path <- if (length(args) >= 1) args[1] else "results/formalrx/synth_gap.csv"
out_path <- if (length(args) >= 2) args[2] else sub("\\.csv$", "_r.png", csv_path)

d <- read.csv(csv_path)
d$judge <- factor(d$judge, levels = d$judge)

auc <- rbind(
  data.frame(judge = d$judge, data = "Synthetic errors (FormalRx-Test)", auc = d$auc_synthetic),
  data.frame(judge = d$judge, data = "Real errors (ProofNetVerif)", auc = d$auc_real)
)
auc$panel <- "AUC: synthetic vs real errors"

drop <- data.frame(judge = d$judge, y = d$needed_base - d$needed_base_plus,
                   lo = d$needed_drop_lo, hi = d$needed_drop_hi,
                   panel = "Drop in labels needed when added (%p)")

p1 <- ggplot(auc, aes(judge, auc, colour = data, group = data)) +
  geom_line() + geom_point(size = 2.5) +
  labs(x = NULL, y = "AUC", colour = NULL) +
  facet_wrap(~panel) +
  theme_bw(base_size = 11) +
  theme(legend.position = "bottom", panel.grid.minor = element_blank())

p2 <- ggplot(drop, aes(judge, y)) +
  geom_hline(yintercept = 0, linetype = "dashed", colour = "grey50") +
  geom_pointrange(aes(ymin = lo, ymax = hi)) +
  labs(x = NULL, y = "Percentage points (direct + back-translation = 0)") +
  facet_wrap(~panel) +
  theme_bw(base_size = 11) +
  theme(panel.grid.minor = element_blank())

png(out_path, width = 10, height = 4.4, units = "in", res = 200)
grid::grid.newpage()
grid::pushViewport(grid::viewport(layout = grid::grid.layout(1, 2)))
print(p1, vp = grid::viewport(layout.pos.row = 1, layout.pos.col = 1))
print(p2, vp = grid::viewport(layout.pos.row = 1, layout.pos.col = 2))
invisible(dev.off())
cat("saved:", out_path, "\n")
