# Que peut apporter le GPS aux feux de Tempo ?

Étude de faisabilité sur données synthétiques. Le contrôleur actuel ne reçoit aucun point GPS. La proposition de message reste à discuter avec l’équipe mobile et API.

## Ce qui est prévu dans Tempo

Les histoires usager (local) distinguent trois décisions.

- US-25, US-26 et US-40 prévoient le partage pendant un trajet avec accord, limité au périmètre couvert et désactivable. Les positions mises en attente hors connexion sont renvoyées à la reconnexion. La collectivité ne voit aucune position individuelle.
- US-43 déclenche l’enregistrement par connexion à l’appareil Bluetooth ou CarPlay choisi. Ce déclenchement ne prouve ni le rôle de conducteur ni l’existence d’un guidage.
- US-38 prévoit un guidage que l’usager lance sur un trajet choisi. La prochaine manœuvre est une intention et peut changer. Un trajet habituel enregistré ne suffit pas pour l’attribuer.

Le cahier des charges (local) rattache le GPS à l’historique et aux habitudes. Les principes d’architecture (local) prévoient des lots GPS identifiés, stockés par l’API. L’usage en régulation en direct est une expérimentation supplémentaire. Avant tout essai réel, faire valider cette finalité, le partage associé et la cadence par l’équipe. Le dépôt mobile ne contient pas encore d’implémentation à mesurer.

## Mesure et transport proposés

[Android Location](https://developer.android.com/reference/android/location/Location) et [Apple CLLocation](https://developer.apple.com/documentation/corelocation/cllocation) fournissent les coordonnées, l’heure de mesure et une indication de précision. La vitesse et le cap de déplacement doivent rester facultatifs. Une valeur indisponible reste absente. À l’arrêt, ne pas déduire le sens du trajet de l’orientation du téléphone.

[Android en arrière-plan](https://developer.android.com/develop/sensors-and-location/location/background) peut limiter les relevés à quelques-uns par heure. [Core Location sur iOS](https://developer.apple.com/documentation/corelocation/handling-location-updates-in-the-background) peut différer leur livraison quand l’application est suspendue. Une cadence de 5 ou 10 s est une hypothèse de session active à tester sur appareils, y compris écran verrouillé. Mesurer séparément la fréquence des relevés et leur âge à réception.

Proposition pour le simulateur, avec des coordonnées locales en mètres à la place des coordonnées géographiques. Le mobile transmet à l’API. Le moteur produit ensuite des agrégats par branche entrante.

| Champ | Rôle |
|---|---|
| Référence temporaire de trajet et numéro de mesure | Dédupliquer, retenir le dernier relevé de chaque trajet, sans identifiant de compte côté pilote |
| Heure de mesure et heure de réception ajoutée au serveur | Écarter les données périmées, ne jamais utiliser une donnée avant sa réception |
| Position et précision horizontale | Chercher les routes compatibles dans la géométrie publique |
| Vitesse en m/s et cap de déplacement facultatifs | Aider à distinguer les sens de circulation |
| Prochaine manœuvre prévue, seulement en variante guidée | Tester l’apport du guidage actif sans transmettre la destination |

Pour une première expérience, ignorer en direct tout point vieux de plus de 10 s et les lots historiques rejoués. Dédupliquer les retransmissions. En cas d’ambiguïté entre deux rues, s’abstenir et mesurer ce taux d’abstention. Aucun accès aux identifiants de voie, au trajet futur ou au prochain feu réel de SUMO dans l’estimateur. Les boucles restent actives à 0 % de participation.

## Générer des transmissions simulées

Depuis le dépôt simulation, sur un scénario déjà généré, utiliser par exemple

```powershell
uv run python -m tempo_simulator.control scenarios/trafic/morning --mobile-percent 25 --mobile-period 5 --mobile-seed 0
```

Le contrôleur écrit à nouveau la relecture et `tempo.json`. Le champ `mobile` donne les paramètres, les participants tirés au sort, le nombre de trajets ayant émis et le volume de messages. Le fichier `mobile.jsonl` contient un message par ligne. Sans `--mobile-percent`, la simulation mobile est désactivée et une éventuelle ancienne trace reste sur disque. Un taux explicite de 0 produit une trace vide. En Python, utiliser `run(folder, mobile=MobileConfig(25, 5, 0), save=True)` avec [MobileConfig](../tempo_simulator/mobile.py). Sans sauvegarde, seuls les totaux sont renvoyés.

Le taux est une probabilité par trajet inséré, pas un quota. Un téléphone au maximum par véhicule. La graine détermine un rang, un identifiant synthétique et un décalage d’horloge par trajet. À graine constante, les participants à 10 % sont inclus dans ceux à 25 % et chaque émission à 10 s est aussi présente dans le test à 5 s. L’identifiant synthétique est réutilisable entre essais pour la comparaison et ne constitue pas un mécanisme d’anonymisation.

Les messages contiennent `trip_id`, `sequence`, `measured_s`, `received_s`, `x_m`, `y_m`, `accuracy_m`, `speed_mps` et `bearing_deg`. Les coordonnées sont locales à la carte SUMO, le temps part de zéro. Le cap, en degrés horaires depuis le nord, est absent sous 0,1 m/s. La position et la vitesse sont idéales, sans délai, guidage ni perte. Aucun identifiant de voie, d’intersection ou de véhicule SUMO ne figure dans les messages. Les coordonnées idéales peuvent cependant permettre de deviner une voie. L’association à la carte reste au niveau de la branche.

## Première mesure reproductible

[validate_mobile.py](../validation/validate_mobile.py) relit les feux et les déviations enregistrés. Pour chaque franchissement de boucle amont, on recherche au moins un instant d’émission entre 5 et 15 s avant le passage, sur la même branche et en amont de la boucle. On moyenne tous les décalages entiers de l’horloge pour chaque période. Le script vérifie le total des entrées contre le rapport de contrôle. Les temps de passage futurs et les routes exactes sont réservés à cette évaluation hors ligne.

Hypothèses favorables de cette mesure : tous les véhicules partagent, un téléphone par véhicule, association parfaite à la route, aucune perte ni latence. La fenêtre est un choix expérimental. Un message antérieur à la branche ou reçu moins de 5 s avant le passage ne compte pas ici. Une même voiture peut franchir plusieurs boucles.

| Scénario | Passages | 1 s | 5 s | 10 s | 20 s |
|---|---:|---:|---:|---:|---:|
| Carrefour isolé | 69 | 89,86 % | 67,54 % | 51,45 % | 25,72 % |
| Matin | 1 422 | 69,97 % | 63,38 % | 47,14 % | 23,57 % |
| Perturbations | 2 010 | 73,88 % | 68,12 % | 53,23 % | 26,62 % |

Sur les relectures locales actuelles, depuis le dossier simulation, exécuter

```powershell
uv run python -m validation.validate_mobile --seeds 10 scenarios/feux scenarios/trafic/morning scenarios/trafic/perturbations
```

Pour une nouvelle carte, générer son scénario puis lancer `python -m tempo_simulator.control` avant la mesure. La commande accepte tout dossier disposant des relectures à doubles boucles.

## Transmissions observées sur les mêmes relectures

La commande précédente compare également les messages de 10 tirages indépendants par scénario pour chaque taux et période. La couverture est la fraction des passages ayant au moins un message admissible dans la fenêtre étudiée. Ce premier indicateur utilise la route réelle pour calculer la couverture théorique. Le second indicateur ci-dessous impose aussi une association correcte. Aucune commande de feu ne dépend de ces messages.

| Participation visée | Matin 5 s | Matin 10 s | Perturbations 5 s | Perturbations 10 s |
|---|---:|---:|---:|---:|
| 0 % | 0 % | 0 % | 0 % | 0 % |
| 10 % | 6,55 % | 4,85 % | 7,22 % | 5,69 % |
| 25 % | 15,79 % | 11,84 % | 17,11 % | 13,42 % |
| 50 % | 30,30 % | 22,61 % | 33,09 % | 25,67 % |
| 100 % | 63,52 % | 47,37 % | 68,08 % | 53,23 % |

À 25 % le matin, les deux cadences produisent respectivement 1 939 et 970 messages en moyenne. Les tirages font varier les téléphones et leurs horloges. Ils réutilisent les mêmes trafics, donc ne mesurent pas la variabilité entre villes.

## Association des messages aux routes

Le [module de projection](../tempo_simulator/matching.py) utilise uniquement la carte statique et un message à la fois. Il indexe les axes des chaussées par sens, sans trottoirs, dans une grille de 40 m. Il projette la position sur les segments voisins et calcule la distance restante le long de la route. Il ne consulte ni la circulation ni les trajets SUMO.

Un lancement avec `--mobile-percent` produit aussi `matches.jsonl`. Chaque résultat reprend le trajet synthétique, la séquence et la seconde de mesure. Le champ `match` vaut `null` en cas d’abstention. Sinon il contient la route orientée (`edge`), son nœud aval (`downstream`), la présence de feux à ce nœud (`signal`), la distance jusqu’au bout de la route (`remaining_m`) et un niveau de confiance indicatif. Une route peut se terminer par une sortie de carte ou un carrefour sans feu. Aucune hypothèse sur le mouvement suivant. Le pilote reste indépendant de ces résultats.

Les seuils sont expérimentaux. On rejette une mesure future, non reçue, vieille de plus de 10 s ou dont le rayon de précision dépasse 15 m. La projection doit tomber sur la route à une distance latérale inférieure à la demi-largeur plus la précision et 0,5 m de tolérance. À partir de 1,5 m/s, un écart de cap supérieur à 60° exclut la route. Le coût ajoute un mètre par tranche de 10° à la distance latérale. Si l’écart entre les deux meilleures routes ne dépasse pas le rayon de précision avec un minimum de 1 m, on s’abstient. Les catégories high et medium sont des heuristiques sans calibration probabiliste.

### Mesure des erreurs

```powershell
uv run python -m validation.validate_mobile scenarios/feux scenarios/trafic/morning scenarios/trafic/perturbations --seeds 5 --sigma-m 5
```

Le bruit est réservé au banc d’essai. À chaque point, les deux axes reçoivent des erreurs gaussiennes indépendantes d’écart-type 5 m. Le rayon fourni au module vaut 7,55 m, soit environ 68 % de probabilité de contenir le point réel dans ce modèle. Tous les résultats acceptés à ce niveau de bruit sont classés medium. La vitesse et le cap restent idéaux. Refaire avec `--sigma-m 0` pour la référence. Les mêmes tirages et perturbations sont utilisés aux instants communs des différentes configurations.

Sur cinq tirages, avec participation intégrale et émission toutes les 5 s, résultats cumulés par message, y compris les messages dans les carrefours. Les erreurs de distance sont calculées uniquement pour les routes correctement identifiées.

| Scénario | Bruit par axe | Corrects | Erronés | Abstentions | Précision sur les acceptés | Erreur absolue moyenne |
|---|---:|---:|---:|---:|---:|---:|
| Matin | 0 m | 34 081 | 0 | 4 741 | 100 % | 0 m |
| Matin | 5 m | 24 999 | 1 531 | 12 292 | 94,23 % | 3,85 m |
| Perturbations | 0 m | 78 448 | 3 | 7 904 | 99,996 % | 0 m |
| Perturbations | 5 m | 50 653 | 4 195 | 31 507 | 92,35 % | 3,90 m |

Une affectation à une route depuis l’intérieur d’un carrefour est comptée comme une erreur. Les identifiants réels sont exclusivement utilisés pour noter la réponse. Le champ `matched_coverage_percent` exige au moins un message correctement associé dans la fenêtre de 5 à 15 s avant la boucle. Il ne mesure pas une prédiction d’arrivée. La simulation ne reproduit ni les erreurs GPS persistantes, ni les erreurs de cap, ni les biais de carte d’une ville réelle.

## Estimations par branche

Lancer `uv run python -m validation.validate_estimation` depuis le dépôt simulation. Le rapport `scenarios/estimation.json` contient les configurations, les résultats cumulés et par carte. Les tables de fréquences sont enregistrées dans `scenarios/estimates/`. Le pilote réactif ne reçoit encore aucune prédiction. Chaque variante est évaluée sur la même relecture et les mêmes franchissements. Le script ne réalise aucun entraînement RL.

### Deux questions distinctes

- `arrival_10s` est la probabilité d’au moins une entrée sur la boucle amont de cette branche pendant les dix secondes suivantes, dans l’intervalle ]t, t+10].
- `queue_beyond_20m` est la probabilité qu’une file arrêtée dépasse déjà 20 m. Pour constituer la référence SUMO, on exige sur au moins une voie une suite de voitures sous 0,5 m/s, la première à 10 m au plus de la ligne, les suivantes espacées de 10 m au plus entre leurs avant, jusqu’à une voiture au-delà de 20 m. Cette définition exclut les files en mouvement et les arrêts isolés loin du feu.

Les étiquettes utilisent la vérité physique dans [le banc d’essai](../validation/validate_estimation.py) uniquement. Les entrées de [l’estimateur](../tempo_simulator/estimation.py) sont prises à t, puis les étiquettes futures sont complétées dix secondes plus tard. Les messages ne sont utilisables qu’après réception. Le dernier relevé de chaque trajet expire après dix secondes. Une association ambiguë plus récente annule l’ancienne. Pour un point encore en amont de la boucle, le temps restant est calculé à vitesse constante, en déduisant l’âge de la mesure. On compte séparément les arrivées plausibles et les véhicules presque immobiles, dans les classes 0, 1, 2 ou plus. Les mesures de boucle incluent présences, bilan des compteurs et activité sur 10 et 30 secondes.

Chaque mode apprend les fréquences des deux événements. Les observations rares sont rapprochées de la fréquence globale pour les boucles seules et des estimations des boucles pour la combinaison. Une combinaison inconnue revient aux boucles. Le GPS seul utilise la fréquence globale comme référence. Une information constante dans un groupe ne modifie pas son estimation. Cette propriété est vérifiée sur chaque carte à 0 %.

Exemple de rechargement pour 25 % de participation et 5 secondes entre messages

```python
import json
from pathlib import Path
from tempo_simulator.estimation import Estimator

model = Estimator.from_rows(
    json.loads(Path("scenarios/estimates/mobile-25-5s.json").read_text())
)
# Après mise à jour des boucles et réception des derniers messages
# estimate = model.predict(history.features(), phones.features(t).get(edge, (0, 0)))
```

### Comparaison sur cartes réservées

Sept familles de villes avec tous les carrefours équipés. Graines 700 à 727 pour l’ajustement, 728 à 741 pour l’évaluation, avec des demandes de 540 ou 1 800 véhicules/h. Graines 742 à 748 pour le test de forte charge à 4 200 véhicules/h. Échantillonnage toutes les deux secondes de t=30 à t=590 sur un profil du matin. Une réalisation GPS par carte, bruit de 5 m par axe, sans latence, cap et vitesse idéaux. Le taux de participation est connu lors du choix de la table. Aucune carte lyonnaise utilisée.

Le score de Brier est la moyenne des erreurs quadratiques de probabilité. Plus il est faible, mieux c’est. Les scores cumulés pondèrent les cartes selon le nombre de branches et d’instants. Les champs ECE mesurent l’écart de calibration sur dix classes de probabilité. Les alarmes de file utilisent un seuil de 50 %. Les fenêtres se chevauchent, ces observations ne sont donc pas des essais indépendants.

| 25 % à 5 s | Arrivées, test | Arrivées, forte charge | File, test | File, forte charge |
|---|---:|---:|---:|---:|
| Fréquence globale | 0,16045 | 0,26178 | 0,009956 | 0,113335 |
| Boucles | 0,14376 | 0,21624 | 0,003766 | 0,027475 |
| GPS | 0,14085 | 0,23103 | 0,008681 | 0,093443 |
| Combinaison | 0,12896 | 0,19770 | 0,003617 | 0,027453 |

La combinaison améliore le score d’arrivée sur les 21 cartes de test. L’écart de calibration sur les 14 cartes ordinaires augmente toutefois de 1,33 à 1,52 point. Les files longues représentent 1,01 % des observations ordinaires et 11,57 % en forte charge. En forte charge, la combinaison réduit les fausses alertes de 904 à 862 mais augmente les files manquées de 1 723 à 1 788. Conserver les boucles comme référence pour ce second indicateur.

Avant de piloter les feux, vérifier la sensibilité aux participations non uniformes, aux erreurs persistantes et aux profils de trafic différents. Un meilleur score de prévision ne mesure pas un gain de temps de trajet.

## Jusqu’où remonte la file ?

[Le modèle de file](../tempo_simulator/queues.py) est une expérience hors ligne. [Le banc d’essai](../validation/validate_queues.py) réutilise la même relecture pour tous les taux de participation, avec un bruit GPS indépendant de 5 m par axe, des messages toutes les 5 ou 10 s et une réalisation mobile par carte. Les feux continuent de suivre le pilote réactif à boucles. Aucune prédiction ne modifie les feux.

```powershell
uv run python -m validation.validate_queues
uv run python -m validation.validate_queues --targeted
```

Le premier rapport, `scenarios/queues.json`, utilise les sept familles de cartes. Les graines 840 à 867 servent à ajuster les tables statistiques. Les graines 868 à 881 servent à les évaluer, aux mêmes demandes de 1 800 et 4 200 véhicules/h pendant 600 s. Les sept cartes 882 à 888 reçoivent 5 400 véhicules/h. Le second rapport, `scenarios/queues-targeted.json`, utilise des tables réajustées sur douze cartes et testées sur six autres, avec rivière, réseau radial ou centre-ville. La demande monte à 7 800 véhicules/h pendant 900 s. Ce débit demandé peut dépasser le débit que le simulateur réussit à insérer.

### Ce que voit le modèle

Toutes les variantes disposent de la longueur de la branche et du nombre de voies par classes. Les boucles fournissent les présences courantes, les durées occupées sur les 31 derniers échantillons et le bilan des compteurs. Le GPS apporte la distance du téléphone presque immobile le plus éloigné sur la branche, classée par tranche et selon le franchissement de 70 % de la longueur. On utilise uniquement le dernier message reçu par trajet, âgé de 10 s au plus et associé à une route. L’absence de téléphone arrêté forme une classe à part. Les probabilités et la fraction moyenne proviennent des fréquences observées à l’apprentissage, avec repli sur les estimations des boucles en cas de combinaison inconnue.

### Référence SUMO utilisée uniquement pour noter

- La file est continue depuis la ligne, vitesse inférieure à 0,5 m/s, premier avant à 10 m au plus de la ligne, écart entre les avant de deux voitures successives de 10 m au plus. On mesure jusqu’au pare-chocs arrière de la dernière voiture. La précédente étude binaire utilisait son avant. On retient la voie où la file est la plus longue. Une branche dont une voie est saturée peut encore écouler des véhicules par les autres voies.
- Les quatre classes sont 0 à 20 m inclus, plus de 20 à 50 m inclus, plus de 50 à 100 m inclus et plus de 100 m. La première inclut l’absence de file. Le score `band` est la somme des quatre erreurs quadratiques de probabilité, moyennée sur les observations.
- La part de rue occupée est la longueur de cette file divisée par la longueur de la branche, arrondie au point de pourcentage pour l’évaluation. `mae` mesure l’erreur absolue moyenne en points, `long_mae` la restreint aux files dépassant 50 m.
- Le premier risque est de franchir 80 % de la longueur dans les 10 s suivantes. Le second exige une file à 10 m au plus de l’amont et une voiture immobilisée depuis au moins 3 s sur le dernier raccordement interne vers cette même voie. C’est un indice de blocage, sans preuve de sa cause. Les voies sans carrefour en amont et les événements déjà actifs sont exclus du risque correspondant. `near` et `block` sont des scores de Brier. La précision moyenne de classement des blocages figure dans `block_average_precision`.
- Les observations commencent à 30 s, se répètent toutes les 2 s et s’arrêtent 10 s avant la fin de la demande. Les fenêtres se chevauchent. Les scores cumulés donnent plus de poids aux cartes riches en branches. `block_starts` compte les débuts de blocage par route, plusieurs débuts pouvant appartenir au même bouchon.

### Résultats à 25 % de participation, toutes les 5 s

| Évaluation | Observations | Erreur boucles | Erreur GPS | Erreur combinée | Gain relatif face aux boucles |
|---|---:|---:|---:|---:|---:|
| 14 cartes de test | 127 293 | 4,91 pts | 9,19 pts | 4,62 pts | 5,80 % |
| 7 cartes en surcharge | 72 217 | 7,84 pts | 12,48 pts | 7,50 pts | 4,40 % |
| 6 cartes ciblées | 120 249 | 14,19 pts | 24,18 pts | 13,05 pts | 8,06 % |

Sur les files de plus de 50 m des 14 cartes de test, l’erreur passe de 26,29 à 24,09 points. Les gains sont donc compatibles avec des erreurs individuelles encore considérables. Le score des quatre classes s’améliore de 5,08 %, 4,18 % et 7,83 % sur les trois groupes.

Les gains pour le passage à 80 % restent inférieurs à 1 % dans les trois groupes à ce réglage. Le score de blocage se dégrade de 0,03 %, 0,23 % et 0,31 %. L’essai ciblé compte 47 débuts de blocage en apprentissage et 16 en test, dont 79 fenêtres positives sur 87 721 fenêtres admissibles en test. Peu d’événements indépendants et aucune amélioration convaincante ne justifient un automatisme de sécurité. Tester d’abord la fraction occupée comme information additionnelle, tout en conservant les verrouillages indépendants.
