# Guide détaillé du simulateur SUMO

Les études et chiffres ci-dessous décrivent les campagnes de décembre 2026. Les sorties locales ne sont pas incluses. Voir le [démarrage rapide](../README.md) pour la démonstration autonome.

### Générer une nouvelle ville SUMO

Depuis le dossier `simulation` sous PowerShell, exécuter

```powershell
uv run python -m tools.city_explorer --type districts --cols 8 --rows 6 --signals 0.75 --seed 42
Start-Process .\scenarios\districts-8x6-42\index.html
```

Le dossier contient aussi `city.sumocfg` pour SUMO et `config.json` pour reproduire le scénario. Changer la graine ou utiliser `--output` avec un dossier neuf pour conserver les résultats précédents. Le lanceur propose `districts`, `grid`, `river`, `irregular` et `downtown`. Les autres familles restent disponibles par configuration JSON. Pour utiliser une configuration téléchargée, lancer `uv run python -m tempo_simulator .\config.json .\scenarios\ma-ville`.

Le type `districts` exige au moins trois colonnes et trois lignes. Il déforme une grille, place les grands axes autour d’un noyau dense et retire des rues secondaires en préservant la connectivité. La proportion de feux est arrondie au nombre entier le plus proche. Les débits synthétiques du lanceur sont des hypothèses de démonstration. La simulation interactive de SUMO utilise son programme natif par défaut. Les cartes de l’atlas sont statiques.

Atlas local des 13 réseaux (local) · [Génération, contrôles et limites](CATALOGUE.md)

[Récompense RL et comparaison des pilotes de référence](RECOMPENSE.md)

Suivi des expériences — [A · Arrivées](ARRIVEES.md) · [B · Saturation](SATURATION.md) · [C · Pression et essais à programmer](PRESSION.md#essais-à-programmer) · [Observations pour un agent](INTERFACE.md#observation-pour-un-agent).

Générer une ville, sa circulation automobile et ses traversées piétonnes à partir d'un fichier JSON, puis ouvrir le scénario directement dans SUMO. Les déplacements sont synthétiques. Le projet utilise Python 3.12 et SUMO 1.29.0, sans dépendance au moteur de régulation.

## Premier quartier

Depuis la racine du dépôt `simulation`, avec [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked
uv run python -m tempo_simulator examples/quartier.json scenarios/essai
uv run sumo-gui -c scenarios/essai/city.sumocfg --start
```

Le délai graphique est de 150 ms par seconde simulée. Pour ralentir, augmenter le champ **Delay** ou ajouter `--delay 500` à la commande. Pour démarrer en pause, retirer `--start`. À la fin, **No** garde la carte ouverte au dernier instant. Pour revoir le trafic, recharger le scénario puis relancer la lecture. Le délai ne concerne que SUMO GUI.

Sans interface graphique, utiliser `uv run sumo -c scenarios/essai/city.sumocfg --no-step-log --duration-log.statistics --end 1800`. La limite de 1 800 s donne au trafic le temps de s'écouler après les derniers départs. Vérifier les compteurs Running et Waiting avant de conclure que tout le monde est arrivé. La téléportation automatique est désactivée.

Le dossier de sortie doit être nouveau. Il contient la configuration, le bilan de génération (`summary.json`), les sources du réseau, le réseau compilé, les itinéraires et le fichier de lancement `city.sumocfg`. Déplacer le dossier entier pour partager un scénario. Pour rejouer exactement le même trafic, ouvrir à nouveau le fichier de lancement.

## Choisir une ville

Chaque exemple est autonome. Pour ouvrir le quartier irrégulier à 25 carrefours, exécuter depuis ce dépôt

```powershell
uv run python -m tempo_simulator examples/irregular.json scenarios/irregular
uv run sumo-gui -c scenarios/irregular/city.sumocfg --start
```

| Exemple | Forme et dimensions |
|---|---|
| [isolated](../examples/isolated.json) | Un carrefour à quatre branches, quatre passages piétons |
| [corridor](../examples/corridor.json) | Six feux sur un axe, avec des entrées latérales |
| [grid](../examples/grid.json) | Grille rectangulaire de 4 × 4 avec voies de présélection |
| [irregular](../examples/irregular.json) | 25 intersections, axes décalés, T et sens uniques |
| [radial](../examples/radial.json) | Carrefour central à cinq branches et trois anneaux |
| [river](../examples/river.json) | Deux rives reliées par un seul pont à double sens. La rivière est une coupure du réseau, sans décor dans SUMO. |
| [downtown](../examples/downtown.json) | Grille déformée avec une cible de 45 % de sens uniques |

## Modifier le scénario

Copier [le fichier d'exemple](../examples/quartier.json) et modifier les paramètres souhaités.

| Paramètre | Effet |
|---|---|
| `city.topology` | Nom d'un exemple du tableau. L'option historique `irregular` reste acceptée à la place de `topology`. |
| `city.cols`, `city.rows` | Dimensions des grilles. Pour `river`, utiliser un rectangle complet d'au moins 2 × 2. |
| `city.intersections` | Alternative aux dimensions. La dernière rangée peut être incomplète sur une grille. Le total inclut les intersections sans feux. |
| `city.arms`, `city.rings` | Pour le radial, 4 ou 5 branches et un centre, soit 1 + branches × anneaux carrefours. Les longueurs doivent permettre de construire les cordes du dernier anneau. |
| `city.min_road_length`, `city.max_road_length` | Distance entre centres en mètres, 50 à 250 par défaut, minimum 40. La chaussée utile est plus courte après découpe des intersections. |
| `city.main_roads`, `city.max_lanes` | Deux axes prioritaires par défaut, plafond de 1 à 3 voies automobiles par sens. Les axes principaux sont à 50 km/h, les autres à 30 km/h. |
| `city.signalized_ratio` | Fraction de carrefours à feux, arrondie au nombre entier le plus proche. Les grandes intersections sont équipées en priorité. |
| `city.one_way_ratio` | Fraction cible de rues intérieures à sens unique. Les accès restent à double sens. La connectivité prime sur la cible. Comparer `one_way_requested` et `one_way` dans le bilan. |
| `city.turning_lanes` | Élargit les approches dans la limite de `max_lanes`. SUMO décide des connexions. `turn_only_lanes` compte les voies exclusivement à gauche ou exclusivement à droite après compilation. |
| `city.pedestrian_crossings` | Demande à SUMO de créer trottoirs et passages piétons. `crossings` indique le nombre obtenu. |
| `city.seed` | Fixe les longueurs de rues, la géométrie et le nombre de voies. |
| `traffic.seed` | Fixe les tirages de départs, d'origines et de destinations. Modifier uniquement cette graine pour conserver la même ville. |
| `traffic.duration_s` | Durée de génération des départs, en secondes. Les véhicules continuent de circuler ensuite. |
| `traffic.vehicles_per_hour` | Débit moyen attendu sur l'ensemble du réseau. Le nombre de départs suit une loi de Poisson. Utiliser ce débit ou `load`. |
| `traffic.load` | Multiplicateur du seuil de congestion estimé automatiquement pour cette configuration. |
| `traffic.driver_mix` | Poids relatifs des profils `cautious`, `regular`, `brisk`. Facultatif. |
| `traffic.district_walk_share` | Fraction des départs piétons qui visent une autre rue du quartier, entre 0 et 1. Par défaut 0. |
| `traffic.incidents` | Liste de fermetures temporaires de voies ou de limitations de vitesse. |
| `traffic.profile` | `steady`, `peak`, `mixed`, `morning`, `evening` ou `custom`. |
| `traffic.zone_seed` | Oriente les zones indépendamment des départs. Par défaut 0. |
| `traffic.pedestrians_per_hour` | Débit global de piétons, par défaut 0. Activer les passages piétons sur la carte. |
| `traffic.platoon_size` | Taille maximale des groupes partageant un trajet. Par défaut 1. |

## Génération du trafic

Les profils `steady` et `peak` conservent les déplacements entre portes distinctes. Le second multiplie le débit par 0,75 puis 1,5 puis 0,75 sur les trois tiers de la période. Pendant le tiers central, 45 % des tirages privilégient une entrée.

Les profils suivants utilisent des zones et autorisent des départs comme des destinations à l'intérieur du réseau.

| Profil | Demande |
|---|---|
| `mixed` | Débit constant et échanges équilibrés entre zones |
| [morning](../examples/morning.json) | Même courbe de débit que `peak`. En pointe, le trajet logements vers bureaux reçoit 58 % du poids total. |
| [evening](../examples/evening.json) | Pour les mêmes graines et paramètres, les rues de départ et d'arrivée sont échangées pendant la pointe. Les chemins sont recalculés pour respecter les sens uniques. |
| [custom](../examples/custom.json) | Créneaux libres. L'exemple simule une sortie groupée depuis les commerces. |

Pour comparer les deux sens de pointe sur le même quartier, générer les deux scénarios puis ouvrir chacun dans SUMO.

```powershell
uv run python -m tempo_simulator examples/morning.json scenarios/matin
uv run python -m tempo_simulator examples/evening.json scenarios/soir
uv run sumo-gui -c scenarios/matin/city.sumocfg --start
```

Le zonage projette les milieux des rues sur un axe aléatoire et les répartit en trois bandes avec des nombres de rues proches. Les rues périphériques sont incluses. Les deux directions d'une rue appartiennent à la même zone. Le tirage choisit deux rues distinctes, puis recherche le trajet le plus rapide à vide parmi les orientations possibles. Les positions internes se situent à 35 % du tronçon de départ et 65 % du tronçon d'arrivée. Il s'agit d'une approximation des accès riverains. Sur un carrefour isolé, tous les déplacements restent entre portes.

Pour `custom`, chaque élément de `windows` définit une fin exclusive `until_s`, un poids de débit `factor` et une matrice `od` de poids positifs ou nuls. Les lignes indiquent les origines, les colonnes les destinations, dans l'ordre logements, commerces, bureaux. Une diagonale positive nécessite deux rues dans la zone. La dernière fenêtre finit à `duration_s`. Les facteurs sont normalisés selon la durée des créneaux pour conserver le débit moyen demandé.

Les groupes réutilisent un trajet et demandent un départ toutes les deux secondes, sans franchir la limite du créneau. Le volume tiré reste identique. SUMO décide quand chaque insertion est possible. Les piétons disposent de tirages séparés. Par défaut ils traversent entre deux trottoirs opposés. Avec `district_walk_share`, une partie des piétons rejoint le milieu d'une autre rue sans carrefour commun avec la rue de départ. SUMO choisit le chemin. Sur un carrefour isolé ou en l'absence de destination admissible, ils effectuent la traversée locale. Le nombre de marches longues est consigné dans `summary.json`.

### Débit adapté à la carte

L'[exemple avec perturbations](../examples/incident.json) combine les options de trafic. Pour le générer et le regarder, exécuter

```powershell
uv run python -m tempo_simulator examples/incident.json scenarios/incident
uv run sumo-gui -c scenarios/incident/city.sumocfg --start --demo
```

Le mode `load` demande au moins 300 s de départs. Avant d'appliquer les incidents, le générateur simule le même profil sur trois graines fixes à chaque débit. Pour chaque graine, le coût moyen inclut le temps entre la demande et l'arrivée, y compris les files d'insertion. Les demandes inachevées sont comptées jusqu'à la fin des 900 s de vidange. Le seuil choisi est une hausse de 50 % du coût médian des trois essais par rapport à 240 véhicules/h.

La recherche double le débit puis resserre quatre fois l'intervalle autour du franchissement. Le débit demandé vaut `load` multiplié par la borne haute. Si le seuil reste introuvable jusqu'à 15 360 véhicules/h, fixer directement `vehicles_per_hour`. Le coût peut fluctuer entre les essais. Inspecter `calibration.json` pour voir les bornes, les trajets inachevés et les avertissements. Ce repère dépend du plan de feux fixe, de la durée et des flux synthétiques. Il ne mesure pas une capacité physique ou une saturation observée à Lyon.

Pour comparer deux contrôleurs ou rejouer une perturbation, garder la valeur `vehicles_per_hour` obtenue dans `summary.json` à la place de `load` et conserver les graines. Le scénario compilé se rejoue sans réétalonnage.

### Perturbations et conduite

Les incidents sont enregistrés dans `incidents.add.xml`. Utiliser l'identifiant d'une voie automobile de `city.net.xml`, en vérifiant les permissions car l'indice 0 peut désigner un trottoir. Un incident par voie, de `begin_s` inclus à `end_s` exclu.

- `closure` interdit temporairement la voie et ses raccordements directs. Les véhicules déjà engagés peuvent la quitter. Au moins une voie automobile du même sens doit rester ouverte. Les itinéraires d'origine sont conservés, donc certains mouvements peuvent attendre la réouverture.
- `slowdown` impose `speed_kmh` sur la voie puis rétablit sa vitesse nominale. Les incidents représentent des restrictions de circulation, sans simuler une collision.

Les profils de conduite utilisent des hypothèses synthétiques. Ils sont tirés indépendamment des trajets et des horaires.

| Profil | Accélération (m/s²) | Intervalle souhaité (s) | Fraction de la vitesse limite |
|---|---:|---:|---:|
| cautious | 1,7 | 1,70 | 85 % |
| regular | 2,4 | 1,30 | 96 % |
| brisk | 3,0 | 1,05 | 100 % |

`demand.json` détaille les zones par tronçon, les débits attendus et les matrices de déplacements réellement tirées par créneau. `summary.json` distingue les trajets internes, entrants, sortants et de transit. Ces volumes représentent les demandes avant simulation.

## Organisation

- [layout.py](../tempo_simulator/layout.py) place les carrefours, les rues et les portes puis choisit les sens uniques en préservant un chemin alternatif.
- [city.py](../tempo_simulator/city.py) compile les intersections et les plans fixes avec SUMO, puis contrôle les accès et les sorties du réseau.
- [demand.py](../tempo_simulator/demand.py) gère les créneaux et les départs, [zones.py](../tempo_simulator/zones.py) les itinéraires par zone et [walks.py](../tempo_simulator/walks.py) les marches.
- [generate](../tempo_simulator/__init__.py) assemble un scénario complet. [La commande](../tempo_simulator/__main__.py) charge le JSON et appelle cette même fonction.

Les flux ne sont pas calibrés sur Lyon. Le [pilotage expérimental des feux](SIGNALS.md) fonctionne sur les scénarios générés, indépendamment du RL.

### Expériences de trafic

- `uv run python -m validation.validate_cities --traffic` rejoue les sept familles à 540 véhicules et 180 piétons par heure pendant 600 s, avec trois profils de conduite, des marches de quartier et une vidange jusqu'à 4 200 s. Le rapport est dans `scenarios/validation-traffic.jsonl`. Les incidents et le mode de charge automatique sont testés séparément dans `tests/test_traffic.py`.
- `uv run python -m validation.validate_load` compare quatre débits sur le même quartier de 25 carrefours, matin et soir, pour cinq graines de demande. Dans `scenarios/load.json`, `end` indique les compteurs après 900 s et `drain` après 1 800 s supplémentaires. `waiting` compte les demandes non insérées, `on_road` tous les véhicules présents, y compris ceux en circulation. Les résultats dépendent du plan fixe et du réseau. Les commandes remplacent leurs rapports respectifs.

## Vérification

```powershell
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Les tests génèrent des réseaux de 1, 6 et 20 carrefours et vérifient les arrivées dans SUMO, la reproductibilité, l'indépendance des graines et la protection des résultats existants.

Pour le contrôle en série, lancer `uv run python -m validation.validate_cities --count 1000 --workers 8`. Le rapport `scenarios/validation.jsonl` contient une ligne par graine avec la configuration, les compteurs, l'empreinte du réseau source et les avertissements. La commande remplace ce rapport. Utiliser `--report` pour changer le chemin.

Chaque réseau est recompilé deux fois. La comparaison XML ignore les commentaires horodatés. Les chemins sont recherchés entre toutes les portes distinctes. SUMO exécute ensuite un échantillon de trajets à 240 véhicules/h pendant 240 s avec vidange jusqu'à 2 400 s. Le test vérifie les arrivées et les avertissements de collision ou de téléportation. Avec 5 branches et 5 phases de 20 s, SUMO signale un cycle long de 100 s. Cette validation ne mesure ni la capacité en pointe ni la représentativité urbaine. Les empreintes distinguent aussi les variations de géométrie d'une même topologie.

## Étude GPS

Voir [les hypothèses, les mesures et le protocole proposé](MOBILE.md) pour évaluer la contribution de l’application aux observations des feux.

## Piloter la simulation

L’[interface Python](INTERFACE.md) permet de lire la ville, de commander les feux par lots et de tester les estimations par branche.

## Agglomérations procédurales

Depuis le dossier simulation, lancer `uv run python -m tools.city_explorer --gallery` pour créer neuf cartes interactives (local). La galerie alterne trois familles. Les dimensions, les graines des villes, le taux de régulation et le nombre d’échangeurs sont tirés de façon reproductible. Les sous-dossiers nommés par graine contiennent chacun le scénario SUMO, son fichier city.sumocfg et sa configuration JSON. Choisir un dossier neuf avec `--output` pour reproduire une génération existante.

```powershell
uv run python -m tools.city_explorer --gallery --count 12 --seed 819
uv run python -m tools.city_explorer --type metropolis --cols 6 --rows 5 --seed 91 --signals 0.6 --river
uv run python -m tools.city_explorer --type metropolis --cols 7 --rows 6 --seed 92 --signals 0.6 --interchanges 3
```

Les dimensions décrivent le centre (minimum 3 × 3). La graine détermine les extensions, les liaisons transversales et les sens uniques. Le taux de régulation exclut les coudes et raccordements techniques. Les sorties de voie rapide sont prioritaires lors de l’attribution des feux. La distance moyenne des paramètres de longueur sert d’échelle et les tronçons peuvent dépasser ces bornes.

Sans option, la ville associe centre et faubourgs. Avec `--river`, deux ponts concentrent les traversées. Ces deux configurations utilisent le profil du matin entre zones synthétiques. Avec `--interchanges N`, un tronçon de périphérique dénivelé dessert la ville. La demande relie les entrées externes avec 25 % des trajets réservés au transit sur cet axe. Les deux options sont exclusives.

La couche « Demande auto » compte les itinéraires prévus par tronçon et par sens, indépendamment des files réellement formées. Pour isoler l’effet du réseau, fixer le même profil de demande et faire varier séparément les graines de trafic avant toute comparaison. Ces exemples restent hors du catalogue d’évaluation historique.

Sur le périphérique, sélectionner une sortie pour voir les chemins vers la ville et la limite extérieure. Le générateur vérifie les mouvements automobiles dans le réseau SUMO compilé, dans les deux sens. Les points verts signalent les limites du réseau.

Pour ouvrir la galerie depuis le même réseau local, lancer `uv run python -m tools.serve_atlas scenarios/metropolis-42-9/index.html 192.168.1.41/24` en adaptant l’adresse au PC. Ouvrir le lien affiché sur le téléphone. Le serveur partage uniquement cette page en HTTP pendant 12 h par défaut. Utiliser un réseau de confiance et arrêter avec Ctrl+C.
