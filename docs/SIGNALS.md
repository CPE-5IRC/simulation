# Feux de Tempo · simulation uniquement

## Essayer un contrôleur

Depuis `simulation`, pour un nouveau dossier de scénario

```powershell
uv sync --locked
uv run python -m tempo_simulator examples/morning.json scenarios/controle
uv run python -m tempo_simulator.control scenarios/controle
uv run sumo-gui -c scenarios/controle/tempo.sumocfg --start --demo
```

`city.sumocfg` conserve le cycle fixe. La commande de contrôle exécute libsumo en accéléré puis écrit `tempo.json` et un programme temporel pour rejouer les commandes dans SUMO GUI. Relancer la commande remplace ces fichiers. La relecture utilise les mêmes trajets et paramètres. Elle ne s'adapte pas à un changement de demande. La trace peut ne contenir aucun vert pour un groupe sans appel, ou s'interrompre avant le retour au rouge. SUMO peut alors signaler un vert manquant ou une transition incomplète à la fermeture du cycle. La relecture est bornée à la durée enregistrée.

## Du mouvement à la phase

Une ligne de feux peut desservir plusieurs mouvements. Dans SUMO, les indices de liaison déterminent l'ordre des couleurs. Un vert prioritaire est codé G, un vert avec obligation de céder le passage est codé g. Lire les matrices de conflits à partir du bit de droite. Voir [réseaux SUMO](https://sumo.dlr.de/docs/Networks/SUMO_Road_Networks.html) et [signalisation](https://sumo.dlr.de/docs/Simulation/Traffic_Lights.html).

[signals.py](../tempo_simulator/signals.py) traite les réseaux générés à un nœud par contrôleur. Il vérifie la correspondance entre liaisons et voies internes. Par défaut, netconvert reconstruit dans une copie le plan à axes opposés et les priorités internes associées. Deux approches peuvent être groupées si leurs directions sont opposées à environ 30 degrés près et si SUMO les ouvre ensemble. Le groupe reprend alors les priorités G/g. Les verts prioritaires en conflit sont rejetés. Une approche sans partenaire reste individuelle. L'option `--separate` garde les approches séparées. Ces deux configurations peuvent donc différer par leurs règles de priorité interne.

## États, temps et appels

Le [guide de la Métropole de Lyon](https://labdesespacespublics.grandlyon.com/app/uploads/2024/01/Guide-de-conception-des-carrefours-a-feux_v1b_compressed-1.pdf) décrit les temps minimaux et la matrice de sécurité. Le [Cerema](https://doc.cerema.fr/digitalCollection/DigitalCollectionAttachmentDownloadHandler.ashx?documentId=21875&parentDocumentId=21874&skipCopyright=true&skipWatermark=true) décrit le repos au rouge intégral. Les réglages de Tempo restent des hypothèses de simulation.

| État | Fonction et sortie |
|---|---|
| Repos | Tout rouge, sans limite en l'absence de demande. Une phase automobile peut anticiper la demande. Une traversée nécessite un appel. |
| Vert véhicules | Au moins 6 s. Ensuite, maintien, demande de tout autre groupe ou retour au repos. Aucune durée maximale fixe. |
| Jaune véhicules | 3 s imposées. Les usagers qui peuvent s'arrêter le font. Le contrôleur ne peut plus changer de cible. |
| Vert piétons | Automatique à l’ouverture du vert automobile compatible, pour les passages demandés. Une phase piétonne séparée reste possible sur appel. Le vert dure au moins 6 s et couvre la plus longue traversée ouverte à 1 m/s. Les piétons passent directement au rouge. |
| Rouge de dégagement | Laisser sortir les derniers engagés. Au moins 2 s et la durée du plus long trajet interne du groupe sortant, arrondie au supérieur à 7 m/s pour les voitures et 1 m/s pour les piétons. Prolongation si des véhicules occupent encore les voies internes ou des piétons les traversées en cours de fermeture. |

Cette approximation utilise tout le trajet sortant. Une matrice de sécurité détaillée prendrait en compte les points de conflit et le mouvement entrant. Le simulateur connaît l'occupation interne pour le verrouillage. Une telle information demanderait des capteurs adaptés sur le terrain.

Le délai supplémentaire avant réouverture d'un même groupe est désactivé par défaut. Pour reproduire la contrainte expérimentale de 10 s à compter du passage au rouge, utiliser `Rules(min_red=10)`. Le dégagement reste obligatoire dans les deux cas.

L'[IISR, sixième partie, article 110](https://equipementsdelaroute.cerema.fr/IMG/pdf/IISR_6ePARTIE_vc20121231_cle5881f6.pdf) indique 120 s d'attente en fonctionnement normal. Le masque utilise l'âge des appels comme approximation. Il vérifie qu'après chaque choix une succession de services minimaux peut encore ouvrir les groupes demandés à temps. L'ordre utilisé pour ce calcul ne commande pas les feux. Si aucune séquence ne tient dans les délais, la plus ancienne demande admissible passe en priorité. Une transition engagée et un dégagement se terminent toujours. Une intersection bloquée peut entraîner un dépassement. Le compteur d'appel repart à zéro à l'ouverture, même si la file ne s'écoule pas. Ce mécanisme ne garantit donc pas le temps d'attente individuel.

## Traversées sur demande

Le mode par défaut suit le [guide de la Métropole de Lyon, fiche 4.1](https://labdesespacespublics.grandlyon.com/app/uploads/2024/01/Guide-de-conception-des-carrefours-a-feux_v1b_compressed-1.pdf) pour le temps de vert et la réserve de dégagement. La simulation ajoute une seconde au temps de traversée arrondi pour le dégagement. Celui-ci peut se dérouler pendant la fin du vert automobile compatible et le jaune. Le contrôleur attend la libération effective des passages avant la phase suivante. Le temps de vert partagé peut prolonger le minimum automobile.

Chaque passage doit être présent au vert prioritaire dans une phase du réseau SUMO chargé avec les mêmes mouvements automobiles et les mêmes priorités. Un conflit nécessite un tournant permissif `g` et une obligation de céder au piéton confirmée par la matrice SUMO. Un mouvement tout droit en conflit reste exclu. Une phase directionnelle spéciale protégée ne permet pas de conflit. Voir [IISR, sixième partie](https://equipementsdelaroute.cerema.fr/IMG/pdf/IISR_6ePARTIE_VC_20151208_cle26b118.pdf) et [documentation SUMO](https://sumo.dlr.de/docs/Simulation/Traffic_Lights.html).

Un appel arrivé après l’ouverture attend un prochain service pour éviter de modifier la priorité devant des véhicules déjà engagés. Si le vert piéton est encore actif, les arrivants peuvent l’utiliser. Le compteur agrégé suit la plus ancienne traversée encore demandée. Au seuil optionnel de priorité, le contrôleur préfère une phase automobile déjà demandée qui sert tous les appels piétons, si elle est admissible. La taille des actions du modèle reste identique. Pour rejouer une ancienne évaluation, fournir `Rules(shared_walks=False)` avec les autres paramètres historiques.

## Perception locale

Chaque voie automobile entrant dans un carrefour piloté par Tempo reçoit deux boucles E1 SUMO idéales, sans erreur de comptage ajoutée. La boucle amont se situe à 20 m de la ligne d’arrêt. Sur une voie plus courte elle est placée au début de la voie et cette exception apparaît dans `sensors.short_lanes_m`. La boucle au pied du feu couvre les deux derniers mètres pour détecter les véhicules arrêtés en retrait. Les boucles sont créées au lancement du contrôleur et incluses dans la relecture. Le programme fixe d’origine reste indépendant.

Pour la voie `obs.services[i].lanes[j]`, la mesure immuable `obs.readings[i][j]` expose les informations suivantes.

- `upstream_present` et `stop_present` indiquent si la boucle correspondante a été occupée pendant tout ou partie de la dernière seconde.
- `entries` augmente lorsque l’avant d’un véhicule atteint la boucle amont.
- `exits` augmente lorsque l’arrière libère la boucle au pied du feu. Un véhicule arrêté dessus au rouge maintient la présence sans incrémenter les sorties.
- `only_exit` indique la route de sortie uniquement si la géométrie l’impose.
- `estimated_vehicles` estime le nombre de véhicules entre les boucles avec `max(0, entries - exits)`. Les véhicules en mouvement sont inclus.

Pour une branche à plusieurs voies, privilégier `obs.estimated_by_approach`. Ce dictionnaire associe chaque route entrante à son estimation. Les bilans signés des voies sont additionnés avant de ramener les valeurs négatives à zéro. Un véhicule entré par la voie 1 et sorti par la voie 2 contribue donc à zéro au total de la branche. Deux branches opposées gardent des estimations séparées même si elles partagent le vert.

Les compteurs cumulent les passages depuis le début de la simulation, toutes phases confondues. Soustraire deux relevés du même compteur donne les passages sur l’intervalle, même si le contrôleur saute des décisions. Les totaux finaux figurent dans `loop_totals`. La différence entrées moins sorties reste une estimation. Un changement de voie, un départ ou une destination entre les boucles peuvent la fausser même avec des capteurs parfaits.

`obs.counts[i][j]` est un signal binaire de demande sur la voie, actif si au moins une des boucles a détecté une présence. Entre les boucles, un véhicule peut être invisible. Le pilote ne reçoit ni identifiant de véhicule, ni vitesse, ni effectif réel. Pour les piétons, `obs.counts[i]` contient un appel binaire par traversée et `obs.readings[i]` est vide.

## Interface de décision

[control.py](../tempo_simulator/control.py) lit les boucles chaque seconde et simule un bouton piéton à partir du prochain passage demandé. Le calendrier complet, les trajets et l'état caché du réseau ne sont pas fournis au contrôleur.

```python
from tempo_simulator.control import run, actuated

stats = run("scenarios/controle", policy=actuated, decision=2)
```

Une politique reçoit un objet Observation immuable et renvoie un entier de `obs.legal`. Les valeurs sont KEEP (-1), REST (-2) et les indices locaux des services. `obs.pending` signale les appels. Un groupe peut être demandé avant l'arrivée d'un véhicule. Il est également possible de demander le repos malgré une demande, sous réserve du délai d'attente. La cible est verrouillée pendant la transition. Le pilotage à la seconde est indépendant de l'intervalle de décision. En l'absence de choix, la machine exécute seule l'unique action autorisée. Au repos elle consulte la politique immédiatement en cas d'appel.

Le pilote de démonstration `actuated` sert le plus ancien appel, cède le vert en présence d'un concurrent après deux secondes sans détection confirmées au moment de la décision ou après 20 s de vert. Sans concurrence, le même délai sans détection permet le repos. Ces préférences appartiennent uniquement à ce pilote.

Pour un futur agent, encoder chaque service par ses présences et variations de compteurs, sa nature piétonne ou automobile, son âge d'appel, son délai de réouverture et son état. Partager les poids entre services et masquer les actions interdites avant échantillonnage. Ne pas apprendre les identifiants de voies. Accumuler les coûts entre décisions, y compris pendant les transitions imposées, et tenir compte du temps écoulé pour l'actualisation. Comparer ensuite au même contrôleur réactif. Voir les [paramétrages d'action étudiés en RL](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0277813) et la [reprise de phase](https://arxiv.org/abs/2407.14775).

## Vérifier

`uv run python -m validation.validate_signals` produit `scenarios/signals.json` sur 42 réseaux, six par famille, avec 600 s de demande et jusqu'à 1 800 s de vidange. Les cinq variantes utilisent les mêmes demandes par carte. Les moyennes donnent le même poids à chaque scénario. Les secondes automobiles incluent la file d'insertion. Les secondes piétonnes comptent les vitesses sous 0,1 m/s, quelle qu'en soit la cause. Le maximum d'appel mesure la durée avant ouverture. Le diagnostic `stopped_120s_at_end` recense les véhicules encore immobilisés en fin d'épisode par voie. Les tests de charge avec incident restent séparés de cette comparaison. Aucun résultat n'établit une conformité réglementaire ou une autorisation de pilotage sur voirie.

## Robustesse et incidents

Depuis le dossier simulation, lancer les essais et rejouer le cas de référence dans un nouveau dossier.

```powershell
uv run python -m validation.validate_stress
uv run python -m tempo_simulator examples/incident.json scenarios/reprise
uv run python -m tempo_simulator.control scenarios/reprise
uv run python -m tempo_simulator.replay scenarios/reprise
```

Le fichier `tempo.sumocfg` seul rejoue le calendrier des feux. **Dès que le rapport contient des déviations, utiliser le lecteur Python** qui rejoue aussi les changements de trajet enregistrés aux secondes correspondantes. Le scénario brut `city.sumocfg` ne contient jamais cette logique.

### Changement de trajet après un virage manqué

Toutes les 10 s, le simulateur examine les véhicules de tête immobilisés depuis au moins 120 s à moins de 2 m de la ligne. Si leur voie ne dessert pas la prochaine route prévue, il cherche un détour accessible à partir de cette voie vers la même route finale, sans revenir sur la route courante. Il retient le temps estimé le plus court parmi les solutions trouvées. Une seule déviation par véhicule. En l’absence de solution, le véhicule reste dans la simulation. Les temps déjà perdus restent comptabilisés. Les véhicules sur une voie compatible restent en file, quelle que soit leur attente. Le simulateur ne force aucun franchissement ni changement de voie.

Cette hypothèse de comportement peut influencer les résultats. Les seuils sont expérimentaux. La logique utilise le trajet privé du conducteur et reste extérieure au pilote. Pour comparer à trajets strictement inchangés, utiliser `run(folder, recover=False)` ou `--no-recovery`. Toujours préciser le mode et le nombre de déviations dans les comparaisons.

### Lire le rapport

`scenarios/stress.json` compare le cycle fixe avec déviations, le réactif sans déviation (raw) et le même réactif avec déviations sur trois graines. La demande est identique entre incident et témoin. Les trois autres cas testent 4 800 véhicules/h et 900 piétons/h pendant 600 s. Les volumes demandés ne sont pas forcément insérés immédiatement.

- `unfinished_at_demand_end`, `unfinished_after_1800s` et `unfinished` suivent la résorption de la file, y compris les véhicules en attente d’insertion. Le banc de stress accorde jusqu’à 3 600 s après la demande. Le second indicateur est nul au sens JSON si la simulation s’arrête trop tôt avec du trafic restant.
- `missed_turns_at_end` recense les têtes de file mal placées. `detours` enregistre les deux trajets et la seconde de changement.
- `longest_extension` indique le plus long maintien consécutif au rouge après dégagement minimal et les voies ou traversées occupées à sa dernière seconde. `clearance_extension_s` additionne les prolongations par intersection.
- `longest_call` décrit la demande de phase la plus ancienne avant ouverture. `max_ped_stop_s` mesure une immobilisation individuelle continue, toutes causes confondues. Consulter aussi `warnings` pour les blocages signalés par SUMO.

Lors des essais historiques à 30 m, sur la graine 15 avec incident, sans déviation, deux véhicules mal placés entraînent une remontée de file jusqu’à n2x3. À 4 500 s il reste 105 véhicules. Avec deux déviations, tous arrivent à 1 675 s. Sur le radial, les graines 15 et 16 dépassent l’objectif de 120 s de demande pendant le dégagement de r1a0. Le verrouillage reste actif tant que le carrefour est occupé. La graine 16 produit deux avertissements piétons sur la traversée de r2a0. Ces alertes restent à surveiller même si tous les trajets se terminent.
