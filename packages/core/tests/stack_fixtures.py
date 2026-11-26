"""Small but framework-faithful sample repos, one per stack, for derive_domain tests."""
from __future__ import annotations

from pathlib import Path

STACKS: dict[str, dict[str, str]] = {
    "dotnet": {
        "Shop.Api/Shop.Api.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"></Project>",
        "Shop.Api/Controllers/OrdersController.cs": "[ApiController]\npublic class OrdersController : ControllerBase {\n  public async Task<IActionResult> Get(int id) { return Ok(); }\n}",
        "Shop.Api/Controllers/CustomerController.cs": "[ApiController]\npublic class CustomerController : ControllerBase { }",
        "Shop.Api/Services/OrderService.cs": "public class OrderService : IOrderService { }",
        "Shop.Api/Services/IOrderService.cs": "public interface IOrderService { }",
        "Shop.Api/Models/OrderStatus.cs": "public enum OrderStatus\n{\n    Pending = 0,\n    Paid = 1,\n    Shipped = 2,\n    Cancelled = 9\n}",
        "Shop.Api/appsettings.json": "{ \"ConnectionStrings\": { \"Db\": \"Server=x;Password=hunter2secret\" } }",
        "Shop.Tests/OrdersControllerTests.cs": "public class OrdersControllerTests { }",
    },
    "dotnet_minimal": {   # dotnet/eShop style: Minimal APIs in <Service>.API/Apis/*Api.cs
        "src/Catalog.API/Catalog.API.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"></Project>",
        "src/Catalog.API/Program.cs": "var app = builder.Build();\napp.MapCatalogApi();\napp.MapGet(\"/health\", () => \"ok\");\napp.Run();",
        "src/Catalog.API/Apis/CatalogApi.cs": "public static class CatalogApi {\n  public static RouteGroupBuilder MapCatalogApi(this IEndpointRouteBuilder app) {\n    var api = app.MapGroup(\"api/catalog\");\n    api.MapGet(\"/items\", GetAllItems);\n    return api;\n  }\n}",
        "src/Ordering.API/Ordering.API.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"></Project>",
        "src/Ordering.API/Apis/OrdersApi.cs": "public static class OrdersApi {\n  public static void MapOrdersApiV1(this IEndpointRouteBuilder app) { app.MapGroup(\"api/orders\").MapPost(\"/\", Create); }\n}",
        "src/Ordering.API/Application/Services/OrderingService.cs": "public class OrderingService { }",
        "src/Ordering.Domain/AggregatesModel/OrderAggregate/OrderStatus.cs": "public enum OrderStatus\n{\n    Submitted = 1,\n    AwaitingValidation = 2,\n    StockConfirmed = 3,\n    Paid = 4,\n    Shipped = 5,\n    Cancelled = 6\n}",
    },
    "fastapi": {
        "pyproject.toml": "[project]\nname='svc'\n",
        "app/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
        "app/api/routes/items.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/items')\ndef list_items():\n    print('debug')\n    return []\n",
        "app/api/routes/users.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.post('/users')\ndef create(): ...\n",
        "app/services/item_service.py": "def get_items(): ...\n",
        "app/models.py": "import enum\nclass ItemStatus(str, enum.Enum):\n    DRAFT = 'draft'\n    PUBLISHED = 'published'\n    ARCHIVED = 'archived'\n",
        "tests/test_items.py": "def test_x():\n    print('ok')\n",
    },
    "django": {
        "manage.py": "#!/usr/bin/env python\n",
        "polls/views.py": "from django.http import HttpResponse\ndef index(request):\n    return HttpResponse('ok')\n",
        "polls/models.py": "from django.db import models\nclass QuestionStatus(models.TextChoices):\n    OPEN = 'open'\n    CLOSED = 'closed'\n",
        "accounts/views.py": "def login(request): ...\n",
    },
    "express": {
        "package.json": "{\"name\":\"web\"}",
        "server/routes/products.js": "const router = require('express').Router();\nrouter.get('/', (req, res) => { console.log('x'); res.json([]); });\nmodule.exports = router;\n",
        "server/routes/cart.js": "const router = require('express').Router();\nrouter.post('/add', (req, res) => {});\n",
        "server/services/productService.js": "module.exports = { list() {} };\n",
        "client/src/pages/Products.jsx": "export default function Products() { debugger; return null; }\n",
        "client/src/components/ProductCard.jsx": "export const ProductCard = () => null;\n",
    },
    "nest": {
        "package.json": "{\"name\":\"nest-api\"}",
        "src/invoices/invoices.controller.ts": "@Controller('invoices')\nexport class InvoicesController { @Get() all() {} }\n",
        "src/invoices/invoices.service.ts": "export class InvoicesService {}\n",
        "src/invoices/invoice-status.enum.ts": "export enum InvoiceStatus {\n  Draft = 'DRAFT',\n  Sent = 'SENT',\n  Paid = 'PAID',\n}\n",
        "src/invoices/invoices.controller.spec.ts": "describe('x', () => {});\n",
    },
    "spring": {
        "pom.xml": "<project/>",
        "src/main/java/org/acme/owner/OwnerController.java": "@Controller\nclass OwnerController {\n  @GetMapping(\"/owners\") String list() { System.out.println(\"x\"); return \"\"; }\n}\n",
        "src/main/java/org/acme/vet/VetController.java": "@RestController\nclass VetController { }\n",
        "src/main/java/org/acme/owner/OwnerService.java": "class OwnerService { }\n",
        "src/main/java/org/acme/visit/VisitStatus.java": "public enum VisitStatus { SCHEDULED, COMPLETED, CANCELLED; }\n",
        "src/test/java/org/acme/owner/OwnerControllerTests.java": "class OwnerControllerTests { }\n",
    },
    "go": {
        "go.mod": "module example.com/svc\n",
        "internal/http/orders_handler.go": "package http\nfunc Register(r *gin.Engine) {\n  r.GET(\"/orders\", list)\n  fmt.Println(\"hi\")\n}\n",
        "internal/http/payments_handler.go": "package http\nfunc RegisterPay(mux *http.ServeMux) { mux.HandleFunc(\"/pay\", pay) }\n",
        "internal/orders/order_service.go": "package orders\ntype OrderService struct{}\n",
        "internal/orders/status.go": "package orders\ntype OrderStatus int\n\nconst (\n\tStatusNew OrderStatus = iota\n\tStatusPaid\n\tStatusShipped\n)\n",
        "internal/http/orders_handler_test.go": "package http\n",
    },
    "rails": {
        "Gemfile": "source 'https://rubygems.org'\n",
        "app/controllers/articles_controller.rb": "class ArticlesController < ApplicationController\n  def index; binding.pry; end\nend\n",
        "app/controllers/comments_controller.rb": "class CommentsController < ApplicationController\nend\n",
        "app/services/article_publisher_service.rb": "class ArticlePublisherService; end\n",
        "app/models/article.rb": "class Article < ApplicationRecord\n  enum status: { draft: 0, published: 1, archived: 2 }\nend\n",
        "spec/controllers/articles_controller_spec.rb": "describe ArticlesController do; end\n",
    },
    "laravel": {
        "composer.json": "{}",
        "app/Http/Controllers/BookingController.php": "<?php\nclass BookingController extends Controller { public function show() { dd($x); } }\n",
        "app/Services/BookingService.php": "<?php\nclass BookingService {}\n",
    },
}


def build(root: Path, stack: str) -> Path:
    """Write the sample repo for `stack` under root/stack and return its path."""
    base = root / stack
    for rel, text in STACKS[stack].items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return base
