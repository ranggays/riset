import { createServerSupabaseClient } from "@/lib/supabase/server";
import { redirect } from "next/navigation";
import { connection } from "next/server";
export default async function AuthProtected(
    {children}: {children: React.ReactNode}
){
    await connection();
    
    const supabase = await createServerSupabaseClient();
    const user = await supabase.auth.getUser();

    if(!user) redirect("/login");

    return children;
}