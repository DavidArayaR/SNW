INSERT INTO roles (code) VALUES ('admin'),('editor'),('viewer')
ON DUPLICATE KEY UPDATE id=id;

INSERT INTO centers (code,name,color,sort_order) VALUES
('SMPT','Salud Mental Para Todos','#1D4ED8',1),
('MVyS','Más Vida y Salud','#0F766E',2),
('CMS','Centro Mentalidad Saludable','#6D28D9',3),
('Prosalud','Prosalud','#B45309',4)
ON DUPLICATE KEY UPDATE id=id;

INSERT INTO categories (code,name,color,sort_order) VALUES
('ads','Publicidad','#1D4ED8',1),('bulk','Mensajes masivos','#0F766E',2),
('crm','CRM','#6D28D9',3),('other','Otros','#B45309',4)
ON DUPLICATE KEY UPDATE id=id;

INSERT INTO channels (code,name,color,sort_order) VALUES
('meta','Meta Ads','#1D4ED8',1),('google','Google Ads','#0F766E',2),
('whatsapp','WhatsApp API','#6D28D9',3),('custom','Gastos personalizados','#B45309',4)
ON DUPLICATE KEY UPDATE id=id;

INSERT INTO catalog (center_id,category_id,channel_id)
SELECT c.id,k.id,h.id FROM centers c CROSS JOIN categories k CROSS JOIN channels h
WHERE c.code IN ('SMPT','MVyS','CMS','Prosalud') AND (
(k.code='ads' AND h.code IN ('meta','google')) OR
(k.code IN ('bulk','crm') AND h.code='whatsapp') OR
(k.code='other' AND h.code='custom'))
ON DUPLICATE KEY UPDATE active=catalog.active;
