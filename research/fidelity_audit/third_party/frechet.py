"""pytorch-fid의 calculate_frechet_distance를 그대로 옮긴 파일.

원본: github.com/mseitzer/pytorch-fid, src/pytorch_fid/fid_score.py
  Copyright 2018 Institute of Bioinformatics, JKU Linz
  Licensed under the Apache License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0)
  Code adapted from https://github.com/bioinf-jku/TTUR

pytorch-fid 패키지를 import하면 torchvision까지 불러오는데, torch와 버전이 안 맞는 환경에서 깨져서
이 함수만 떼어 왔다. 바꾼 것: 최신 SciPy의 sqrtm에 disp 인자가 없어서 그 부분만 버전에 맞게 부른다.
"""
import inspect

import numpy as np
from scipy import linalg

_HAS_DISP = "disp" in inspect.signature(linalg.sqrtm).parameters


def _sqrtm(a):
    return linalg.sqrtm(a, disp=False)[0] if _HAS_DISP else linalg.sqrtm(a)


def calculate_frechet_distance(mu1, sigma1, mu2, sigma2, eps=1e-6):
    """Numpy implementation of the Frechet Distance.
    The Frechet distance between two multivariate Gaussians X_1 ~ N(mu_1, C_1)
    and X_2 ~ N(mu_2, C_2) is
            d^2 = ||mu_1 - mu_2||^2 + Tr(C_1 + C_2 - 2*sqrt(C_1*C_2)).

    Stable version by Dougal J. Sutherland.
    """
    mu1 = np.atleast_1d(mu1)
    mu2 = np.atleast_1d(mu2)

    sigma1 = np.atleast_2d(sigma1)
    sigma2 = np.atleast_2d(sigma2)

    assert mu1.shape == mu2.shape, \
        'Training and test mean vectors have different lengths'
    assert sigma1.shape == sigma2.shape, \
        'Training and test covariances have different dimensions'

    diff = mu1 - mu2

    # Product might be almost singular
    covmean = _sqrtm(sigma1.dot(sigma2))
    if not np.isfinite(covmean).all():
        msg = ('fid calculation produces singular product; '
               'adding %s to diagonal of cov estimates') % eps
        print(msg)
        offset = np.eye(sigma1.shape[0]) * eps
        covmean = _sqrtm((sigma1 + offset).dot(sigma2 + offset))

    # Numerical error might give slight imaginary component
    if np.iscomplexobj(covmean):
        if not np.allclose(np.diagonal(covmean).imag, 0, atol=1e-3):
            m = np.max(np.abs(covmean.imag))
            raise ValueError('Imaginary component {}'.format(m))
        covmean = covmean.real

    tr_covmean = np.trace(covmean)

    return (diff.dot(diff) + np.trace(sigma1)
            + np.trace(sigma2) - 2 * tr_covmean)
