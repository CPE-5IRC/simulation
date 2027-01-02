# Expérience B — Peut-on anticiper une saturation en aval ?

Sur une route A → B, A cherche à savoir si une file arrêtée atteindra 80 % de la longueur d’au moins une voie à un moment des dix prochaines secondes. Une voie très encombrée peut coexister avec une voie libre. Cette cible signale un risque et ne mesure pas directement la capacité d’insertion.

## Mesures sur 18 villes de test

Le test couvre 524 480 couples route-seconde, dont 21 147 positifs (4,03 %). Les fenêtres se chevauchent. Les scores globaux donnent plus de poids aux grandes cartes. Les probabilités sont évaluées par le score de Brier (plus bas est meilleur) et la précision moyenne AP (plus haute est meilleure). Précision et rappel sont mesurés au seuil choisi pour chaque modèle sur 12 autres cartes en maximisant F1.

| Informations de A | Brier | AP | Précision | Rappel |
|---|---:|---:|---:|---:|
| Local | 0,04082 | 0,069 | 8,4 % | 26,9 % |
| Présence aval seule, seuil 8 s sur 10 | — | 0,227 | 19,3 % | 92,1 % |
| Local + messages aval de base | 0,02738 | 0,508 | 41,0 % | 57,9 % |
| + estimation de file sans GPS | 0,02756 | 0,466 | 38,6 % | 63,9 % |
| + estimation avec GPS 10 % | 0,02587 | 0,508 | 49,1 % | 58,1 % |
| + estimation avec GPS 25 % | 0,02536 | 0,521 | 48,7 % | 61,0 % |
| + estimation avec GPS 50 % | 0,02500 | 0,528 | 48,3 % | 64,5 % |
| + estimation avec GPS 100 % | 0,02436 | 0,554 | 53,2 % | 58,5 % |

La présence brute est un indicateur, sans calibration probabiliste. Les messages de base réduisent l’erreur quadratique de 32,9 % face au local sur l’ensemble du test et améliorent le Brier sur 18 cartes sur 18. Le modèle local reste légèrement moins bon que la fréquence constante d’apprentissage (Brier proche de 0,039). À format identique, la file estimée avec GPS 25 % améliore le Brier sur 17 cartes sur 18 face à la file estimée sans GPS. Les seuils diffèrent, ce qui explique qu’une meilleure AP ne s’accompagne pas nécessairement d’un rappel supérieur.

## Anticiper ou reconnaître une situation existante ?

Avec la file estimée à 25 % de participation GPS, le seuil choisi est proche de 0,271. Quand la file atteint déjà 80 %, 97,8 % des alertes correspondent à une saturation dans la fenêtre suivante. Sur les 508 418 observations qui ne sont pas encore saturées, 5 511 sont suivies d’une saturation. La précision retombe à 13,9 % et le rappel à 39,3 %. L’AP passe de 0,0195 en local à 0,1002 avec messages de base et 0,1205 avec GPS 25 %. Le statut courant réel sert exclusivement à cette analyse.

Pour distinguer les fenêtres répétées d’un même événement, on compte séparément les débuts précédés de dix secondes consécutives sous le seuil et disposant d’un historique de prédictions complet. Les dix dernières secondes de chaque simulation sont exclues de ce décompte. Sur 661 franchissements du seuil après préchauffage, 500 remplissent ces conditions.

| Signal | Alerte dans les 10 s précédentes | Dont au moins 5 s avant |
|---|---:|---:|
| Local | 182 | 172 |
| Présence ≥ 8 s sur 10 | 416 | 387 |
| Messages de base | 265 | 217 |
| Messages et estimation GPS 25 % | 283 | 235 |

Une alerte persistante avant un début compte aussi. L’indicateur de présence déclenche 100 964 alertes route-seconde contre 26 486 pour le modèle avec GPS 25 %. Le nombre de débuts annoncés seul favorise les méthodes qui alertent souvent.

## Limites pour la commande

- Les routes de moins de 50 m concentrent 8 395 des 21 147 fenêtres positives. Avec GPS 25 %, l’AP vaut 0,650 sur ces routes et 0,386 sur les autres.
- Second indicateur SUMO, une file arrivant à 10 m de l’entrée de la voie et un véhicule arrêté au moins 3 s sur le dernier raccordement interne qui la dessert. Seulement 767 fenêtres positives. Parmi les 26 486 alertes du modèle GPS 25 %, 546 coïncident avec cet indicateur dans les 10 s suivantes (2,1 %). Aucune conclusion sur une impossibilité absolue de s’insérer.
- SUMO a signalé des recherches de connexion sans itinéraire pendant la campagne. Les simulations se sont terminées sans collision ni téléportation détectée. La récupération des virages manqués reste activée. La demande aux frontières peut dépasser le nombre de véhicules effectivement insérés.
- Conserver un risque continu pour une prochaine comparaison de commande. Une interdiction automatique de vert sur ce seuil serait difficile à justifier. Aucun gain sur l’attente ou les temps de trajet n’est mesuré ici.

## Protocole reproductible

Depuis le dossier simulation, lancer `uv run --with scikit-learn==1.10.0 -m validation.validate_saturation`. Les tables de file existantes de `scenarios/estimates` sont requises et peuvent être reconstruites avec `uv run python -m validation.validate_queues`. L’option `--reuse` réemploie les matrices si les paramètres de collecte restent identiques. Les résultats détaillés sont dans `scenarios/saturation/results.json`.

- 54 nouvelles graines, six familles de villes. 24 cartes d’apprentissage (648 560 observations), 12 de validation (302 720), 18 de test. Lyon reste réservé. Deux pilotes par ville, réactif et cyclique. 480 secondes, 30 de préchauffage, 440 de prédictions. Demande matinale de 1 800, 4 200 ou 6 600 véhicules/h. Aucun incident ajouté.
- Le modèle local utilise la géométrie et les champs que A produit pour la route (couleur et sorties dédiées ou partagées). B fournit en complément sa couleur, ses sorties et la présence sur les boucles amont. L’estimation de file optionnelle est recalculée chez B avec les tables existantes sur les mêmes trajectoires pour chaque cohorte. Seul ce scalaire rejoint les entrées de A. Positions bruitées de 5 m par coordonnée, émission toutes les 10 s. Aucun GPS individuel transmis au voisin.
- La vérité terrain reprend la mesure de `validate_queues.py`. Depuis le feu, vitesse inférieure à 0,5 m/s, fronts espacés de 10 m au maximum, longueur jusqu’au pare-chocs arrière du dernier véhicule. Aucune mesure cachée en entrée. La cible couvre t+1 à t+10 inclus, sans compléter les fins d’épisode.
- Sept modèles de gradient boosting à hyperparamètres fixes et une règle de présence. Les modèles et seuils ne sont pas déployés. Dans le JSON, `onset` isole les observations non saturées, `lead` compte les événements et `blocking` réévalue les mêmes alertes sur le second indicateur.
