# ETA vers la prochaine station

Données GPS simulées. Le test historique a déjà été consulté. Seule la validation sert à sélectionner le modèle.

Évolution de la MAE de validation de 9.718 à 1.606 s. Gain relatif +83.47 %.

![MAE sur validation](validation.svg)

| Version | Modèle | MAE validation (s) | MAE test (s) | RMSE test (s) | R² test |
|---|---|---:|---:|---:|---:|
| v1 | HistGradientBoosting | 9.718 | 10.039 | 16.279 | 0.8295 |
| v1 | RandomForest | 14.459 | 14.875 | 21.215 | 0.7105 |
| v1 | Ridge | 14.573 | 14.850 | 22.171 | 0.6838 |
| v1 | BaselineStation | 29.328 | 29.602 | 37.206 | 0.1095 |
| v2 | RandomForest | 1.622 | 1.706 | 8.603 | 0.9524 |
| v2 | HistGradientBoosting | 2.352 | 2.434 | 9.183 | 0.9458 |
| v2 | Ridge | 5.806 | 6.002 | 15.311 | 0.8492 |
| v2 | BaselineStation | 29.328 | 29.602 | 37.206 | 0.1095 |
| v2_corrige | RandomForest | 1.606 | 1.819 | 7.787 | 0.9610 |
| v2_corrige | HistGradientBoosting | 2.335 | 2.564 | 8.528 | 0.9532 |
| v2_corrige | Ridge | 6.044 | 6.294 | 15.356 | 0.8483 |
| v2_corrige | BaselineStation | 29.328 | 29.602 | 37.206 | 0.1095 |

La V2 originale contient une erreur d’unité temporelle. Elle est affichée pour le diagnostic uniquement.
Le gain relatif est positif lorsque l’erreur diminue. La validation indépendante est présentée séparément.
