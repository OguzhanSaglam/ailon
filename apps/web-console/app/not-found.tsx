import Link from "next/link";
export default function NotFound() { return <main className="empty" style={{ minHeight: "100dvh", alignContent: "center" }}><strong>Sayfa bulunamadı</strong><p>Bağlantı eski olabilir veya kayıt silinmiş olabilir.</p><Link className="btn primary" href="/">Genel bakışa dön</Link></main>; }
