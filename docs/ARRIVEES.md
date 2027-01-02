# Anticiper un passage sur la boucle amont

Sur chaque route reliant deux carrefours pilotés, prédire si au moins une entrée sera comptée dans les h prochaines secondes. Une entrée est un franchissement de boucle, même si le véhicule s’arrête ensuite. L’absence de franchissement ne prouve pas l’absence de demande.

## Protocole

- 24 villes d’apprentissage, 12 autres de test et une carte supplémentaire avec fermeture et ralentissement de la seconde 100 à 260. Lyon reste à part. Les six familles de cartes apparaissent des deux côtés de la séparation.
- Deux pilotes par carte, réactif et cyclique (18 s visées, sous contraintes de sécurité). Demande matinale de 540, 1 800 ou 4 200 véhicules/h à l’échelle de la ville. Les niveaux de demande ne garantissent pas la même saturation d’une ville à l’autre.
- 360 s par simulation. Une observation par route et par seconde de t = 30 à t = 329, avec toutes les cibles calculées par différence des compteurs entre t et t + h. Les 444 000 exemples d’apprentissage et 237 000 de test se recouvrent dans le temps. Les 25 800 observations de la carte perturbée sont analysées séparément sur l’ensemble de la simulation.
- Entrées communes aux modèles locaux, historique des boucles, longueur et nombre de voies, couleur locale et durée de phase. La communication ajoute la couleur amont et les sorties dédiées et partagées des 10 dernières secondes. Aucun trajet futur ni identifiant de carte en entrée.
- GPS toutes les 10 s, bruit simulé de 5 m d’écart type par coordonnée, participants emboîtés sur les mêmes trajectoires. Les deux agrégats existants comptent les téléphones repérés à l’arrêt et ceux dont l’arrivée est estimée sous 10 s, hors zone et plafonnés à deux par catégorie. Cette représentation favorise potentiellement l’horizon de 10 s.
- Régression logistique standardisée et gradient boosting, paramètres fixes. 2 architectures × 5 horizons × 5 taux GPS × 2 modes de communication = 100 ajustements. La référence constante utilise la fréquence d’arrivée sur l’apprentissage.
- Score de Brier, moyenne des écarts au carré entre probabilité et événement binaire. Plus petit est meilleur. Les moyennes globales pondèrent chaque observation également et donnent donc davantage de poids aux grandes cartes.

## Résultats sur les 12 villes de test

Gradient boosting, avec GPS à 25 % dans les deux dernières colonnes.

| Horizon | Fréquence constante | Local | Local + amont | Local + GPS | Local + amont + GPS |
|---|---:|---:|---:|---:|---:|
| 5 s | 0,11561 | 0,08504 | 0,07688 | 0,07447 | 0,06854 |
| 10 s | 0,16187 | 0,12534 | 0,11072 | 0,10975 | 0,09924 |
| 15 s | 0,19320 | 0,15277 | 0,13252 | 0,13940 | 0,12350 |
| 20 s | 0,21448 | 0,17179 | 0,14858 | 0,16040 | 0,14145 |
| 30 s | 0,23912 | 0,19392 | 0,17059 | 0,18462 | 0,16495 |

À 10 s, le gain combiné atteint 20,8 % sur le score de Brier. L’ajout de l’amont seul puis du GPS à 25 % améliore le score sur chacune des 12 cartes, les deux pilotes étant moyennés par carte. Avec les deux sources, la régression logistique atteint 0,11271. Le gradient boosting atteint 0,16092 contre 0,20301 en local sur la carte perturbée. Cette carte unique apporte un contrôle complémentaire.

| Participation GPS | Local avec GPS | Avec communication amont |
|---|---:|---:|
| 0 % | 0,12534 | 0,11072 |
| 10 % | 0,11904 | 0,10631 |
| 25 % | 0,10975 | 0,09924 |
| 50 % | 0,09665 | 0,08775 |
| 100 % | 0,07943 | 0,07294 |

La fréquence de l’événement passe de 13,3 % à 5 s à 39,1 % à 30 s. Comparer les modèles au même horizon. Le plus petit score brut ne suffit pas à choisir le meilleur délai de commande.

## Quand la file dépasse la boucle

Diagnostic exploratoire à 10 s. La file de référence est évaluée dans SUMO sur au moins une voie, par une suite de véhicules à moins de 0,5 m/s espacés de 10 m au maximum depuis le feu et dépassant 20 m. Cette information sert uniquement à segmenter les résultats.

| Sous-ensemble | Observations | Local | Amont seul ajouté | Amont et GPS 25 % ajoutés |
|---|---:|---:|---:|---:|
| Sans file dépassant 20 m | 226 840 | 0,12430 | 0,10865 | 0,09648 |
| File dépassant 20 m | 10 160 | 0,14852 | 0,15711 | 0,16097 |
| Présence amont ≥ 8 s sur 10 | 17 609 | 0,13320 | 0,13772 | 0,13808 |

Sur les files longues, le modèle combiné prévoit en moyenne 28,9 % de chances de franchissement contre 22,5 % observés. Le gain global masque une dégradation de 8,4 % dans ce sous-ensemble. Les observations proches dans le temps sont corrélées.

Le critère de présence disponible sur les boucles couvre 9 530 des 10 160 observations de file longue (93,8 %), avec 9 530 sur 17 609 signalements confirmés (54,1 %). Tester séparément la saturation sur de nouvelles cartes avant d’en déduire une stratégie de commande. L’expérience mesure la prévision, sans mesurer de gain de temps de trajet.

## Reproduire

Depuis le dossier simulation, lancer `uv run --with scikit-learn==1.10.0 -m validation.validate_arrivals`. Le script écrit les matrices et les scores dans `scenarios/arrivals/`. L’option `--reuse` réutilise ces matrices et suppose les paramètres de collecte inchangés.

Dans `results.json`, les clés suivent le format modèle-tauxGPS-amont (0 ou 1). Chaque groupe donne son effectif et sa fréquence d’arrivée. La liste `maps` suit les cas 24 à 36, réactif puis cyclique. Le dernier couple correspond à la carte perturbée. Les modèles ne sont pas déployés dans le simulateur.
