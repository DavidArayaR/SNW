"""Verificaciones de precios de Meta sin llamadas externas."""
import json
from pathlib import Path
import sys
from datetime import date, datetime
from decimal import Decimal
import httpx
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from snw.reportes import pricing_meta


class Graph(unittest.TestCase):
    def setUp(self):
        self.dia=date(2025,5,1)
        self.numero="56900000000"
        self.enterContext(patch.object(pricing_meta,"config_all",return_value={
            "SMPT_WSP_PHONE_NUMBER":"+"+self.numero,"SMPT_WSP_PHONE_NUMBER_ID":"123456",
            "SMPT_WSP_WABA_ID":"654321","SMPT_WSP_ACCESS_TOKEN":"ficticio","wa_graph_version":"v26.0"}))
        self.get=self.enterContext(patch.object(httpx.Client,"get"))
        self.inicio=int(datetime(2025,5,1,tzinfo=pricing_meta.ZONA).timestamp())
        self.punto=dict(start=self.inicio,phone_number=self.numero,volume=3,cost=2.31)
        self.cuenta=httpx.Response(200,json={"currency":"CLP"})

    def test_paginas(self):
        self.get.side_effect=[self.cuenta,httpx.Response(200,json={"data":[{"data_points":[self.punto]}],
            "paging":{"next":"https://otro.example","cursors":{"after":"cursor"}}}),
            httpx.Response(200,json={"data":[{"data_points":[self.punto,dict(self.punto,start=self.inicio+1800)]}]})]
        self.assertEqual(pricing_meta.consultar("SMPT",self.dia,self.dia),
                         (self.numero,"CLP",{self.dia:(6,Decimal("4.62"))}))
        self.assertEqual(self.get.call_args.args[0],"654321/pricing_analytics")
        params=self.get.call_args.kwargs["params"]
        self.assertEqual(json.loads(params["phone_numbers"]),[self.numero])
        self.assertEqual(params["after"],"cursor")
        self.assertEqual(params["start"],self.inicio)

    def test_emisor_y_errores(self):
        for respuesta in (httpx.Response(403,json={"error":{"code":200,"message":"privado"}}),
                          httpx.Response(200,json={"data":[{"data_points":[dict(self.punto,phone_number="otro")]}]}),
                          httpx.Response(200,json={"data":[{"data_points":[dict(self.punto,cost=-1)]}]})):
            self.get.side_effect=[self.cuenta,respuesta]
            with self.assertRaises(pricing_meta.ErrorMeta) as error:
                pricing_meta.consultar("SMPT",self.dia,self.dia)
            self.assertNotIn("privado",str(error.exception))


if __name__ == "__main__":
    unittest.main()
