# EfficientNER: A Lightweight Tagger for Low-Resource Named Entity Recognition

> Synthetic demonstration text. This is not a real paper and its numbers are
> invented for testing the Skill; never present it as a scientific result.

## Abstract
Named entity recognition is a core natural-language-processing task, but large
pre-trained taggers are expensive to deploy in low-resource settings. We propose
EfficientNER, a four-layer tagger with lexicon enhancement and a contrastive
objective. With only 10% of the training labels, EfficientNER reaches 84.6% F1 on
the CoNLL benchmark, 2.8 points above a BiLSTM-CRF baseline. On the WNUT
benchmark it reaches 61.2% F1. The method is designed for settings where compute
and annotation are both limited.

## 1 Introduction
Low-resource named entity recognition faces two constraints: scarce annotation
and limited inference budget. Existing pre-trained taggers often require large
GPU memory and hundreds of millions of parameters. This paper asks whether a
compact tagger can remain accurate when only a small labelled subset is
available. The answer matters for field deployments, edge devices, and languages
with few annotated corpora.

## 2 Method
EfficientNER combines three components. A lexicon enhancement module builds a
domain gazetteer from unlabelled text. A four-layer Transformer encoder produces
token representations. A contrastive objective pulls representations of the same
entity type together and pushes different types apart. The model is trained on
10% of the labelled data with a batch size of 32 for 20 epochs.

## 3 Experiments
We evaluate on CoNLL and WNUT. F1 is the primary metric, and we compare with
BiLSTM-CRF and a larger pre-trained tagger. All models use the same train/dev
split. The compact model has 4.2 million parameters and runs on a single CPU for
inference.

## 4 Results
EfficientNER reaches 84.6% F1 on CoNLL, 2.8 points above BiLSTM-CRF. On WNUT it
reaches 61.2% F1, 1.5 points above the same baseline. An ablation shows that the
lexicon module contributes 1.9 points and the contrastive objective contributes
0.7 points. The larger pre-trained tagger remains 3.1 points higher on CoNLL, so
the compact model trades some accuracy for a much smaller footprint.

## 5 Limitations
The evaluation covers two English datasets and does not test cross-lingual
transfer. The lexicon module depends on domain text; performance may drop when
no unlabelled domain text is available. The contrastive objective adds a second
forward pass during training, which increases training time.

## 6 Conclusion
EfficientNER shows that a compact tagger with lexicon enhancement and contrastive
training can recover most of the accuracy of larger models at a fraction of the
deployment cost. Future work will test multilingual transfer and quantization.
