# design.py가 만든 design.csv로 표집 설계별 필요한 사람 라벨(%)을 그린다.
#   Rscript plot_design.R results/design_14b/design.csv results/design_14b/design_r.png

library(ggplot2)

args <- commandArgs(trailingOnly = TRUE)
csv_path <- if (length(args) >= 1) args[1] else "results/design_14b/design.csv"
out_path <- if (length(args) >= 2) args[2] else sub("\\.csv$", "_r.png", csv_path)

d <- read.csv(csv_path)
d$judge <- sub("^backtrans\\[Qwen3-14B->Qwen3-(\\w+):.*\\]$", "Back-translation (\\1)", d$judge)
d$judge <- sub("^Qwen3-(\\w+):strict.*$", "Direct (\\1)", d$judge)
d$judge <- sub("ensemble_mean", "Mean of both", d$judge)
d$judge <- factor(d$judge, levels = unique(d$judge))

# active는 다른 방법보다 훨씬 커서 축을 망가뜨리므로 위를 자르고 따로 표시한다
cap <- 160
d$shown <- pmin(d$needed_pct, cap)
d$capped <- d$needed_pct > cap

p <- ggplot(d, aes(n, shown, colour = method, shape = method)) +
  geom_hline(yintercept = 100, linetype = "dashed", colour = "grey50") +
  geom_line() +
  geom_point(size = 2.2) +
  geom_point(data = subset(d, capped), shape = 2, size = 3, colour = "black") +
  scale_x_continuous(trans = "log2", breaks = sort(unique(d$n))) +
  scale_shape_manual(values = seq_along(unique(d$method))) +
  facet_wrap(~judge, nrow = 1) +
  labs(x = "Human labels (n)", y = paste0("Labels needed vs classical (%), capped at ", cap),
       colour = NULL, shape = NULL) +
  theme_bw(base_size = 11) +
  theme(legend.position = "bottom", panel.grid.minor = element_blank())

ggsave(out_path, p, width = 11, height = 4.8, dpi = 200)
cat("saved:", out_path, "\n")
