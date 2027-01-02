# Atlas des réseaux et du trafic

Ouvrir le lecteur hors ligne (local) et choisir un réseau puis un débit. Le curseur parcourt les cinq minutes de départs par pas de deux secondes. Chaque point correspond à une position SUMO enregistrée. Les feux automobiles sont regroupés par voie, avec un voyant vert si un mouvement est ouvert. Cette vue de diagnostic donne accès à toutes les positions. Aucun enregistrement graphique n’est requis pour entraîner un modèle.

## Contrôle du 26 décembre

Trois graines de réseau, chacune avec sa graine de demande, sept situations par famille, pilote réactif. Les générations restent synthétiques. Trois graines ne permettent pas d’estimer une fréquence de blocage en ville.

| Famille | Trafic auto demandé sur 21 cas | Cas évacués |
|---|---:|---:|
| Carrefour isolé | 1 511 | 21 |
| Passage piéton hors carrefour | 1 303 | 21 |
| Corridor | 2 603 | 21 |
| Grille | 3 347 | 21 |
| Rues irrégulières | 3 372 | 21 |
| Centre-ville à sens uniques | 2 081 | 20 |
| Rivière et pont | 2 977 | 21 |
| Réseau radial | 2 272 | 21 |
| Boulevard | 4 384 | 21 |
| Périphérique | 10 314 | 21 |
| Giratoire à feux | 1 706 | 17 |
| Résidentiel | 1 712 | 21 |
| Quartier mixte | 3 087 | 21 |

268 simulations sur 273 ont évacué toute la demande. Sur 40 669 voitures demandées, 437 n’ont pas terminé après 300 s de demande et 1 800 s de vidange. Les 12 896 piétons ont terminé. SUMO n’a enregistré aucune collision ni téléportation. Un avertissement de piéton bloqué a été relevé en centre-ville.

| Situation à examiner | Voitures restantes |
|---|---:|
| Centre-ville, charge forte, 432 (local) | 78 |
| Giratoire, pointe, 432 (local) | 81 |
| Giratoire, industrie, 433 (local) | 68 |
| Giratoire, pointe, 433 (local) | 102 |
| Giratoire, charge forte, 433 (local) | 108 |

Le giratoire à cinq branches a une voie annulaire à sens unique. Les files peuvent remplir l’anneau et bloquer les entrées. Dans le cas de pointe 432, les cinq segments comptent chacun neuf voitures arrêtées depuis au moins 120 s à la fin. Conserver ces scénarios comme tests de congestion et compter les trajets incomplets. La priorité à l’entrée et la coordination de l’anneau restent à étudier.

Résultats détaillés par graine — 431 (local), 432 (local), 433 (local).

## Génération depuis le dossier simulation

Les paramètres sont dans [catalog.py](../tempo_simulator/catalog.py). Les situations couvrent la nuit, le trafic courant, les commerces, l’industrie, la pointe, une sortie d’école et une charge forte. Seule la charge forte utilise le calibrage relatif. Sa demande atteint 120 % du premier seuil estimé où le temps médian de parcours moyen augmente de moitié sous le plan fixe de SUMO. Les autres débits sont des hypothèses par famille.

```powershell
uv run --locked python -m tempo_simulator examples/catalog-bypass.json scenarios/mon-periph
uv run --locked python -m tempo_simulator.control scenarios/mon-periph
uv run --locked python -m tempo_simulator.replay scenarios/mon-periph
```

Le périphérique est un tronçon ouvert, avec deux chaussées séparées à 80 km/h et des échangeurs en losange. Chaque axe transversal franchit les chaussées sans connexion à niveau. Les carrefours à feux sont aux extrémités urbaines des bretelles. La vue ne représente pas les hauteurs. La récompense locale historique suppose des rues entrantes rattachées à un feu. Il reste à définir l’attribution des coûts sur les sections rapides sans feux avant d’y entraîner le PPO local.

- `axis_share` réserve une fraction de la demande aux deux sens de l’axe principal, à parts égales. Les autres trajets peuvent aussi emprunter cet axe.
- `flows` réserve des parts par paire de portes et intervalle, début inclus, fin exclue. Les indices figurent dans `demand.json`. Compatible avec `steady` et `peak`. Consulter [l’exemple périphérique](../examples/catalog-bypass.json).
- `pedestrian_bursts` ajoute un débit piéton à un carrefour pendant une fenêtre. La demande automobile n’est pas modifiée. Voir [le quartier résidentiel](../examples/catalog-residential.json).
- `interchanges` règle le nombre d’échangeurs. `intersections` règle les branches du giratoire (3 à 8), les feux du boulevard ou la taille des quartiers mixtes et résidentiels (nombre pair à partir de 6). Le radial accepte 4, 5 ou 6 branches.

Pour reconstruire un atlas, choisir un dossier neuf après toute modification du générateur. Le validateur retourne un code non nul si une simulation échoue ou conserve des trajets inachevés. Les traces restent disponibles dans les deux cas.

```powershell
uv run --locked python -m validation.validate_catalog scenarios/catalog --seed 431 --record
uv run --locked python -m tools.build_atlas scenarios/catalog
```
